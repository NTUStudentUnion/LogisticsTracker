"""Odd input must never reach a 500 or a log line; the limiter must survive the housekeeping job."""

import logging
from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.models import TokenScope
from apps.mcp.jobs import delete_stale_counters
from apps.mcp.models import RateCounter
from apps.telegram import limits
from apps.telegram.util import clip_html, is_number

from .conftest import GATEWAY, GATEWAY_SECRET

pytestmark = pytest.mark.django_db

# Characters for which `str.isdigit()` is True and `int()` raises: a superscript, a circled number,
# an Arabic-Indic digit, a Devanagari digit, a fullwidth digit.
ODD_DIGITS = ["²", "①", "٣", "४", "３", "1²", "-²"]


class TestDigits:
    @pytest.mark.parametrize("text", ODD_DIGITS)
    def test_only_ascii_digits_are_numbers(self, text):
        assert not is_number(text)

    def test_ascii_digits_are_numbers(self):
        assert is_number("0") and is_number("12345") and not is_number("") and not is_number("1.5")

    @pytest.mark.parametrize("odd", ODD_DIGITS)
    def test_a_typed_number_that_is_not_one_is_asked_again_never_a_500(
        self, gateway, member, link, make_item, odd, caplog
    ):
        link(member, 111, "wendy_m", access=TokenScope.READ_WRITE)
        make_item("Folding table", owned=5)
        gateway.tap("w:f:storage")
        gateway.tap("w:t:put_in")
        gateway.say("Folding chair")  # now at the quantity question
        with caplog.at_level(logging.DEBUG):
            response = gateway.message(odd)
        assert response.status_code == 200
        assert "whole number" in response.json()["actions"][0]["params"]["text"]
        assert odd not in caplog.text  # what a person typed is not logged

    @pytest.mark.parametrize("odd", ODD_DIGITS)
    def test_a_loan_quantity_that_is_not_a_number(self, gateway, member, link, make_item, odd):
        link(member, 111, "wendy_m", access=TokenScope.READ_WRITE)
        make_item("Folding table", owned=5)
        gateway.tap("w:f:loan")
        pick = next(
            a["callback_data"]
            for action in gateway.say("table")
            for row in action["params"].get("reply_markup", {}).get("inline_keyboard", [])
            for a in row
            if a["callback_data"].startswith("w:i:")
        )
        gateway.tap(pick)
        response = gateway.message(odd)
        assert response.status_code == 200
        assert "Send a number" in response.json()["actions"][0]["params"]["text"]

    @pytest.mark.parametrize("odd", ODD_DIGITS)
    @pytest.mark.parametrize(
        "template",
        ["v:l:{}", "v:s:{}", "p:l:{}:all", "a:l:{}:approve", "a:s:{}:reject", "ok:{}", "no:{}",
         "w:q:{}", "w:i:{}", "w:c:{}", "w:l:{}", "w:r:{}", "w:k:{}", "w:d:{}"],
    )  # fmt: skip
    def test_a_button_with_odd_digits_is_just_out_of_date(
        self, gateway, staff, link, template, odd
    ):
        link(staff, 222, "osc_staff", access=TokenScope.READ_WRITE)
        response = gateway.press(template.format(odd), uid=222, username="osc_staff")
        assert response.status_code == 200

    @pytest.mark.parametrize("odd", ["²", "١٢", "①"])
    def test_a_content_length_that_is_not_a_number_is_refused_not_crashed(self, client, odd):
        response = client.post(
            GATEWAY,
            data=b"{}",
            content_type="application/json",
            CONTENT_LENGTH=odd,
            HTTP_AUTHORIZATION=f"Bearer {GATEWAY_SECRET}",
        )
        assert response.status_code == 411

    def test_a_failure_is_logged_with_where_it_happened_and_never_what_it_said(
        self, gateway, member, link, caplog
    ):
        from unittest import mock

        link(member, 111, "wendy_m")
        with (
            caplog.at_level(logging.DEBUG),
            mock.patch(
                "apps.telegram.gateway.dispatch.handle",
                side_effect=ValueError("invalid literal for int(): 'private-typed-text'"),
            ),
        ):
            assert gateway.message("whatever").status_code == 500
        assert "ValueError at " in caplog.text
        assert "private-typed-text" not in caplog.text


class TestTheLimiterSurvivesHousekeeping:
    """The daily job that tidies request-limit counters reads every row's bucket as a minute. A
    ten- or fifteen-minute window counted in its own units is a tiny number that it took for
    ancient, so it deleted live rows once a day and reset the limit on guessing codes."""

    @pytest.mark.parametrize("window", [60, 600, 900])
    def test_a_live_row_is_not_deleted(self, window):
        assert limits.charge("code:user:1", 5, window_seconds=window) is None
        delete_stale_counters(timezone.now())
        assert RateCounter.objects.filter(key="telegram:code:user:1").exists()

    def test_the_count_carries_on_after_the_job_has_run(self):
        for _ in range(5):
            assert limits.charge("code:user:2", 5, window_seconds=900) is None
        delete_stale_counters(timezone.now())
        assert limits.charge("code:user:2", 5, window_seconds=900) is not None

    def test_a_row_that_really_is_old_is_still_removed(self):
        limits.charge("help:3", 3, window_seconds=600)
        with freeze_time(timezone.now() + timedelta(days=2)):
            delete_stale_counters(timezone.now())
        assert not RateCounter.objects.filter(key="telegram:help:3").exists()

    def test_the_wait_is_the_rest_of_the_window(self):
        with freeze_time("2026-12-16 10:07:00"):
            for _ in range(3):
                limits.charge("start:chat:9", 3, window_seconds=600)
            wait = limits.charge("start:chat:9", 3, window_seconds=600)
        assert wait == 3 * 60  # the window ran from 10:00 to 10:10

    def test_a_window_is_whole_minutes(self):
        with pytest.raises(ValueError):
            limits.charge("x", 1, window_seconds=90)
        with pytest.raises(ValueError):
            limits.charge("x", 1, window_seconds=30)


class TestCuttingHtml:
    def test_short_text_is_untouched(self):
        assert clip_html("<b>hi</b> & bye", 100) == "<b>hi</b> & bye"

    def test_open_tags_are_closed(self):
        out = clip_html("<b>" + "word " * 100 + "</b>", 50)
        assert out.endswith("…</b>") and out.count("<b>") == out.count("</b>")

    def test_nested_tags_are_closed_in_order(self):
        out = clip_html("<b><i>" + "x" * 200, 40)
        assert out.endswith("…</i></b>")

    def test_a_cut_tag_or_entity_is_dropped(self):
        assert "<" not in clip_html("a" * 10 + "<b>bold</b>", 12)
        assert clip_html("aaaaaaaaaa&amp;bbb", 13).endswith("…") and "&am" not in clip_html(
            "aaaaaaaaaa&amp;bbb", 13
        ).replace("&amp;", "")

    def test_a_closed_tag_before_the_cut_is_not_closed_again(self):
        out = clip_html("<b>ok</b> " + "x" * 100, 30)
        assert out.count("</b>") == 1

    def test_a_huge_message_stays_parseable_and_under_telegrams_limit(self):
        text = "".join(f"<b>line {i}</b> &amp; more\n" for i in range(2000))
        out = clip_html(text, 4000)
        assert len(out) <= 4000 + 20
        assert out.count("<b>") == out.count("</b>")
