"""The webhook: Telegram posts updates straight to the site, which answers through the Bot API.

Nothing here reaches Telegram: the Bot API is stubbed with `responses` (`bot_api` in `conftest.py`),
and every assertion about what a person was told is about the call the site made to it. The rules
that decide what a person may do are the gateway's (the same functions), so most of what the
gateway's tests prove is not repeated; what is proved here is what is new: who may post, what is
consumed and when, what is answered, and that every status other than the few chosen ones is a 200.
"""

import hmac
import json
import logging
from unittest import mock

import pytest
import requests
from django.db import connection
from freezegun import freeze_time

from apps.accounts.models import TokenScope
from apps.mcp.models import RateCounter
from apps.telegram import dispatch, replies
from apps.telegram.models import SeenUpdate, TelegramAccount
from apps.telegram.render import Reply

from .conftest import (
    BOT_API,
    BOT_TOKEN,
    GATEWAY_SECRET,
    WEBHOOK,
    WEBHOOK_SECRET,
    message_update,
    press_update,
)
from .test_gateway import BOUND, Stream, chunked, padded

pytestmark = pytest.mark.django_db

MEMBER, STAFF = 111, 222


def ours(caplog):
    """The log records the webhook itself wrote (Django also logs every 5xx it answers)."""
    return [r for r in caplog.records if r.name == "apps.telegram.webhook"]


def only(bot_api):
    """The one call the site made, as (method, params)."""
    assert len(bot_api.calls) == 1, bot_api.calls
    return bot_api.calls[0]


class TestTheMethod:
    @pytest.mark.parametrize("verb", ["get", "put", "patch", "delete", "head", "options"])
    def test_only_post(self, client, verb):
        response = getattr(client, verb)(WEBHOOK)
        assert response.status_code == 405 and response["Allow"] == "POST"

    def test_it_is_checked_before_the_secret(self, client, bot_api):
        # A person's browser asking for the address learns nothing about the secret.
        assert (
            client.get(WEBHOOK, **{"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": "wrong"}).status_code
            == 405
        )
        assert bot_api.calls == []

    def test_the_slash_form_goes_straight_to_the_view_without_a_redirect(self, client, webhook):
        response = client.post(
            WEBHOOK + "/",
            data=b"{}",
            content_type="application/json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=WEBHOOK_SECRET,
        )
        assert response.status_code == 200 and response.json() == {}
        # ... and the same refusal for a wrong secret: it is the same view, not a redirect to one.
        wrong = client.post(WEBHOOK + "/", data=b"{}", content_type="application/json")
        assert wrong.status_code == 401


class TestTheSecret:
    def test_the_right_secret_is_let_in(self, webhook, bot_api):
        response = webhook.message("/help")
        assert response.status_code == 200 and response.json() == {}

    @pytest.mark.parametrize(
        "secret",
        [None, "", "wrong", WEBHOOK_SECRET + "x", WEBHOOK_SECRET[:-1], WEBHOOK_SECRET.upper()],
    )
    def test_a_missing_or_wrong_secret_is_one_identical_401(self, webhook, bot_api, secret):
        response = webhook.message("/help", secret=secret)
        assert response.status_code == 401 and response.json() == {"error": "unauthorized"}
        assert bot_api.calls == []
        assert not SeenUpdate.objects.exists()

    def test_the_gateways_secret_does_not_open_the_webhook_nor_the_other_way_round(
        self, webhook, gateway, bot_api
    ):
        assert webhook.message("/help", secret=GATEWAY_SECRET).status_code == 401
        assert gateway.message("/help", secret=WEBHOOK_SECRET).status_code == 401

    def test_only_telegrams_own_header_counts(self, client, bot_api):
        body = {"data": b"{}", "content_type": "application/json"}
        bearer = {"HTTP_AUTHORIZATION": f"Bearer {WEBHOOK_SECRET}"}
        assert client.post(WEBHOOK, **body, **bearer).status_code == 401
        assert client.post(f"{WEBHOOK}?secret={WEBHOOK_SECRET}", **body).status_code == 401
        client.cookies["X-Telegram-Bot-Api-Secret-Token"] = WEBHOOK_SECRET
        assert client.post(WEBHOOK, **body).status_code == 401
        assert bot_api.calls == []

    def test_the_previous_secret_still_works_during_rotation(self, webhook, settings, bot_api):
        settings.TELEGRAM_WEBHOOK_SECRET = "new-webhook-secret-" + "n" * 40
        settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = WEBHOOK_SECRET
        assert webhook.message("/help", secret=WEBHOOK_SECRET).status_code == 200
        assert webhook.message("/help", secret=settings.TELEGRAM_WEBHOOK_SECRET).status_code == 200
        assert webhook.message("/help", secret="other").status_code == 401

    def test_once_the_previous_one_is_cleared_it_no_longer_works(self, webhook, settings):
        settings.TELEGRAM_WEBHOOK_SECRET = "new-webhook-secret-" + "n" * 40
        settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = ""
        assert webhook.message("/help", secret=WEBHOOK_SECRET).status_code == 401

    def test_with_no_secret_configured_it_fails_closed_and_says_so(
        self, webhook, settings, bot_api, caplog
    ):
        settings.TELEGRAM_WEBHOOK_SECRET = settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = ""
        with caplog.at_level(logging.ERROR):
            first = webhook.message("/help", secret="anything")
            second = webhook.message("/help", secret="")
            third = webhook.message("/help", secret=None)
        assert {first.status_code, second.status_code, third.status_code} == {503}
        assert first.json() == {"error": "not_configured"}
        assert "TELEGRAM_WEBHOOK_SECRET" in caplog.text
        assert [r.levelno for r in ours(caplog)] == [logging.ERROR] * 3
        assert bot_api.calls == [] and not SeenUpdate.objects.exists()

    def test_a_blank_secret_is_never_a_match_for_a_blank_header(self, webhook, settings):
        """A blank setting must not turn into 'an empty header is the secret'."""
        settings.TELEGRAM_WEBHOOK_SECRET = "only-the-previous-" + "p" * 30
        settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = ""
        assert webhook.message("/help", secret="").status_code == 401

    def test_every_configured_secret_is_compared_in_constant_time(self, webhook, settings):
        """Both are compared whatever the first answer is, with `hmac.compare_digest`."""
        settings.TELEGRAM_WEBHOOK_SECRET = "new-webhook-secret-" + "n" * 40
        settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = WEBHOOK_SECRET
        real = hmac.compare_digest
        with mock.patch("apps.telegram.gateway.hmac.compare_digest", side_effect=real) as compare:
            assert (
                webhook.message("/help", secret=settings.TELEGRAM_WEBHOOK_SECRET).status_code == 200
            )
        assert compare.call_count == 2  # the first matched, the second was compared anyway
        with mock.patch("apps.telegram.gateway.hmac.compare_digest", return_value=False) as compare:
            assert webhook.message("/help").status_code == 401
        assert compare.call_count == 2

    def test_the_secret_is_checked_before_the_bot_token(self, webhook, settings):
        """A stranger who guesses wrong learns nothing about how the site is set up."""
        settings.TELEGRAM_BOT_TOKEN = ""
        assert webhook.message("/help", secret="wrong").status_code == 401

    def test_the_secret_is_checked_before_the_body_is_read(self, webhook, bot_api):
        stream = Stream(b'{"update_id": 1}')
        response = webhook.post(b"", secret="wrong", **chunked(stream))
        assert response.status_code == 401 and stream.asked == []


class TestWithoutABotToken:
    """No token, nothing can be answered: refuse before anything is consumed, so that Telegram sends
    the update again and it is not lost."""

    def test_it_is_a_503_and_an_error_in_the_log(self, webhook, settings, bot_api, caplog):
        settings.TELEGRAM_BOT_TOKEN = ""
        with caplog.at_level(logging.ERROR):
            response = webhook.message("/help")
        assert response.status_code == 503 and response.json() == {"error": "not_configured"}
        assert "TELEGRAM_BOT_TOKEN" in caplog.text
        assert [r.levelno for r in ours(caplog)] == [logging.ERROR]

    def test_nothing_is_consumed(self, webhook, settings, bot_api, member, link):
        link(member, MEMBER)
        settings.TELEGRAM_BOT_TOKEN = ""
        assert webhook.message("/help").status_code == 503
        assert webhook.press("v:l:1").status_code == 503
        assert not SeenUpdate.objects.exists()
        assert not RateCounter.objects.exists()  # no rate limit was charged either
        assert bot_api.calls == []

    def test_the_body_is_not_read(self, webhook, settings):
        settings.TELEGRAM_BOT_TOKEN = ""
        stream = Stream(b'{"update_id": 1}')
        assert webhook.post(b"", **chunked(stream)).status_code == 503
        assert stream.asked == []

    def test_the_same_update_is_handled_when_telegram_sends_it_again(
        self, webhook, settings, bot_api, member, link
    ):
        link(member, MEMBER)
        update = message_update(8001, "/help")
        settings.TELEGRAM_BOT_TOKEN = ""
        assert webhook.post(update).status_code == 503
        settings.TELEGRAM_BOT_TOKEN = BOT_TOKEN  # the operator fixes it; Telegram retries
        assert webhook.post(update).status_code == 200
        method, params = only(bot_api)
        assert method == "sendMessage" and params["chat_id"] == MEMBER


class TestTheBody:
    """The bounds are the gateway's (`gateway.read_body`): the same function reads both."""

    def test_a_length_is_required_and_a_big_body_is_refused_unread(self, client, bot_api):
        post = {
            "content_type": "application/json",
            "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": WEBHOOK_SECRET,
        }
        assert client.post(WEBHOOK, data=b"x" * (BOUND + 1), **post).status_code == 413
        assert client.post(WEBHOOK, data=b"{}", CONTENT_LENGTH="", **post).status_code == 411
        assert bot_api.calls == []

    @pytest.mark.parametrize("digits", [4301, 5000])
    def test_a_content_length_of_a_great_many_digits_is_a_413_not_a_500(self, client, digits):
        response = client.post(
            WEBHOOK,
            data=b"{}",
            content_type="application/json",
            CONTENT_LENGTH="9" * digits,
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=WEBHOOK_SECRET,
        )
        assert response.status_code == 413 and response.json() == {"error": "too_large"}

    @pytest.mark.parametrize(("size", "status"), [(BOUND, 200), (BOUND + 1, 413)])
    def test_the_bound_is_exact_for_a_content_length(self, webhook, size, status):
        assert webhook.post(padded(size)).status_code == status

    @pytest.mark.parametrize("encoding", ["chunked", "Chunked", "gzip, chunked"])
    def test_a_chunked_body_is_read_and_handled(self, webhook, bot_api, encoding):
        update = message_update(4001, "/help", uid=424242, username="nobody")
        stream = Stream(json.dumps(update).encode())
        response = webhook.post(b"", **chunked(stream, encoding=encoding))
        assert response.status_code == 200
        method, params = only(bot_api)  # read, understood and answered (a stranger gets a pointer)
        assert method == "sendMessage" and params["chat_id"] == 424242
        assert stream.asked == [BOUND + 1]

    @pytest.mark.parametrize(("size", "status"), [(BOUND, 200), (BOUND + 1, 413)])
    def test_the_bound_is_exact_for_a_chunked_body(self, webhook, size, status):
        assert webhook.post(b"", **chunked(Stream(padded(size)))).status_code == status

    def test_a_huge_chunked_body_is_never_read_past_the_bound_plus_one(self, webhook):
        stream = Stream(b"x" * (BOUND * 50))
        assert webhook.post(b"", **chunked(stream)).status_code == 413
        assert stream.given == BOUND + 1

    @pytest.mark.parametrize("encoding", ["", "gzip", "identity", "chunked, gzip"])
    def test_without_a_length_or_chunking_it_is_a_411_and_nothing_is_read(self, webhook, encoding):
        stream = Stream(b'{"update_id": 1}')
        assert webhook.post(b"", **chunked(stream, encoding=encoding)).status_code == 411
        assert stream.asked == []

    def test_a_server_that_does_not_de_chunk_is_a_411_and_nothing_is_read(self, webhook):
        stream = Stream(b'{"update_id": 1}')
        assert webhook.post(b"", **chunked(stream, terminated=False)).status_code == 411
        assert stream.asked == []


class TestAMalformedUpdate:
    """A non-2xx makes Telegram send the same update again, and one that never gets better can hold
    up the ones behind it. So it is a 200 and a warning that says what kind it claimed to be."""

    @pytest.mark.parametrize(
        "body",
        [
            b"not json",
            b"[]",
            b'"text"',
            b"null",
            b'{"update_id": "1"}',
            b'{"update_id": true, "message": {}}',
            b'{"update_id": 1, "message": []}',
            b'{"update_id": 1, "message": {"from": {"id": "x"}, "chat": {"id": 1}}}',
            b'{"update_id": 1, "callback_query": {"id": "x", "from": {"id": 1}}}',  # inline message
            b"[" * 5000,
            b"\xff\xfe",
        ],
    )
    def test_it_is_a_200_with_nothing_said_and_a_warning(self, webhook, bot_api, caplog, body):
        with caplog.at_level(logging.DEBUG):
            response = webhook.post(body)
        assert response.status_code == 200 and response.json() == {}
        assert bot_api.calls == [] and not SeenUpdate.objects.exists()
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1 and "malformed" in warnings[0].getMessage()

    def test_the_warning_names_the_kind_and_never_what_it_held(self, webhook, caplog):
        update = {
            "update_id": "not-a-number",
            "message": {"text": "PRIVATE-WORDS", "from": {"id": 111, "username": "PRIVATE-NAME"}},
        }
        with caplog.at_level(logging.DEBUG):
            webhook.post(update)
            webhook.post(b"PRIVATE-WORDS but not json")
            webhook.post({"update_id": "x", "my_chat_member": "PRIVATE-WORDS"})
        assert "PRIVATE" not in caplog.text and WEBHOOK_SECRET not in caplog.text
        assert "message, BadUpdate" in caplog.text
        assert "unreadable, JSONDecodeError" in caplog.text
        assert "my_chat_member, BadUpdate" in caplog.text

    def test_an_update_of_a_kind_the_bot_does_not_take_is_just_acknowledged(
        self, webhook, bot_api, caplog
    ):
        with caplog.at_level(logging.DEBUG):
            for update in ({"update_id": 5, "edited_message": {}}, {"update_id": 6, "poll": {}}):
                response = webhook.post(update)
                assert response.status_code == 200 and response.json() == {}
        assert bot_api.calls == [] and not [r for r in caplog.records if r.levelno >= 30]


class TestWhatIsNotForTheBot:
    def raw(self, **message):
        update = message_update(77, "/help")
        update["message"].update(message)
        return update

    @pytest.mark.parametrize(
        "change",
        [
            {"chat": {"id": -100123, "type": "supergroup"}},
            {"chat": {"id": 111, "type": "group"}},
            {"chat": {"id": 111, "type": "channel"}},
            {"from": {"id": 111, "is_bot": True}},
            {"chat": {"id": 222, "type": "private"}},  # not the same person as the sender
            {"text": None},
        ],
    )
    def test_groups_bots_and_odd_chats_get_nothing(self, webhook, bot_api, change):
        body = self.raw(**change)
        if body["message"].get("text") is None:
            del body["message"]["text"]
        response = webhook.post(body)
        assert response.status_code == 200 and response.json() == {}
        assert bot_api.calls == []  # not one call to the Bot API
        assert not SeenUpdate.objects.exists() and not RateCounter.objects.exists()

    def test_a_press_in_a_group_gets_nothing(self, webhook, bot_api):
        update = press_update(80, "v:l:1")
        update["callback_query"]["message"]["chat"] = {"id": -5, "type": "group"}
        assert webhook.post(update).status_code == 200
        assert bot_api.calls == []


class TestHandling:
    """The site handles an update as the gateway does and answers through the Bot API."""

    def test_a_linked_persons_help_is_a_real_send_message_to_their_chat(
        self, webhook, bot_api, member, link
    ):
        link(member, MEMBER, "wendy_m")
        assert webhook.message("/help").status_code == 200
        method, params = only(bot_api)
        assert method == "sendMessage"
        assert params["chat_id"] == MEMBER and params["parse_mode"] == "HTML"
        assert "/loans" in params["text"] and "/find" in params["text"]
        assert params["link_preview_options"] == {"is_disabled": True}
        assert bot_api.rsps.calls[0].request.url == BOT_API + "sendMessage"

    @pytest.mark.parametrize(
        "text", ["/help", "/me", "/dashboard", "/loans", "/find table", "what is this", "/nope"]
    )
    def test_what_the_person_is_told_is_what_the_gateway_would_have_said(
        self, webhook, gateway, bot_api, member, link, make_item, text
    ):
        make_item("Folding table", owned=4)
        link(member, MEMBER, "wendy_m")
        expected = [(a["method"], a["params"]) for a in gateway.say(text)]
        assert expected  # there is something to say
        assert webhook.message(text).status_code == 200
        assert bot_api.calls == expected

    def test_a_loan_card_with_its_buttons_and_a_link_to_the_site_is_sent(
        self, webhook, gateway, bot_api, member, link, make_item, make_loan
    ):
        link(member, MEMBER, "wendy_m")
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        expected = [(a["method"], a["params"]) for a in gateway.say(f"/loan {loan.reference}")]
        webhook.message(f"/loan {loan.reference}")
        assert bot_api.calls == expected
        keyboard = bot_api.calls[0][1]["reply_markup"]["inline_keyboard"]
        assert any("url" in button for row in keyboard for button in row)  # it passed the check

    def test_a_button_press_is_answered_with_the_actions_in_order(
        self, webhook, gateway, bot_api, staff, link, make_item, make_loan, member
    ):
        link(staff, STAFF, "osc_staff", access=TokenScope.READ_WRITE)
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        asked = gateway.tap(f"v:l:{loan.pk}", uid=STAFF, username="osc_staff", message_id=9)
        expected = [(a["method"], a["params"]) for a in asked]
        assert [m for m, _ in expected] == ["sendMessage", "answerCallbackQuery"]
        webhook.press(f"v:l:{loan.pk}", uid=STAFF, username="osc_staff", message_id=9)
        # The same actions in the same order (each press has an id of its own, so not that).
        assert [m for m, _ in bot_api.calls] == [m for m, _ in expected]
        assert bot_api.calls[0] == expected[0]
        assert bot_api.calls[1][1]["callback_query_id"] == "cb5000"  # this press, not another

    def test_pressing_decline_edits_the_message_the_button_was_on_then_answers_the_press(
        self, webhook, bot_api, staff, link, make_item, make_loan, member
    ):
        link(staff, STAFF, "osc_staff", access=TokenScope.READ_WRITE)
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        webhook.press(f"a:l:{loan.pk}:approve", uid=STAFF, username="osc_staff")  # asks to confirm
        (decline,) = [
            button["callback_data"]
            for method, params in bot_api.calls
            if method == "sendMessage"
            for row in params["reply_markup"]["inline_keyboard"]
            for button in row
            if button.get("callback_data", "").startswith("no:")
        ]
        bot_api.rsps.calls.reset()
        webhook.press(decline, uid=STAFF, username="osc_staff", message_id=9)
        assert bot_api.methods == ["editMessageText", "answerCallbackQuery"]
        edit, answer = (params for _, params in bot_api.calls)
        assert edit["chat_id"] == STAFF and edit["message_id"] == 9 and edit["text"] == "Cancelled."
        assert answer["callback_query_id"].startswith("cb")

    def test_an_answer_to_a_button_goes_before_the_edit_when_the_handler_says_so(
        self, webhook, bot_api, member, link
    ):
        link(member, MEMBER)
        reply = Reply(MEMBER, "cb5001", 7)
        reply.answer("Done", alert=True)
        reply.edit("<b>Now</b>")
        with mock.patch.object(dispatch, "handle", return_value=reply):
            webhook.post(press_update(5001, "v:l:1", message_id=7))
        assert bot_api.methods == ["answerCallbackQuery", "editMessageText"]
        assert bot_api.calls[0][1] == {
            "callback_query_id": "cb5001",
            "text": "Done",
            "show_alert": True,
        }

    def test_a_stranger_gets_the_handshake_and_nothing_else(self, webhook, bot_api):
        assert webhook.message("/loans", uid=999, username="stranger").status_code == 200
        method, params = only(bot_api)
        assert method == "sendMessage" and params["chat_id"] == 999
        assert "linked" in params["text"] and "/link" in params["text"]
        assert "LN-" not in params["text"]

    def test_a_stranger_who_keeps_writing_is_answered_a_few_times_and_then_not_at_all(
        self, webhook, bot_api
    ):
        for _ in range(dispatch.HELP_LIMIT + 3):
            assert webhook.message("hi", uid=999).status_code == 200
        assert len(bot_api.calls) == dispatch.HELP_LIMIT

    def test_the_handshake_with_the_sites_token_gets_the_code(self, webhook, bot_api, member):
        from apps.telegram import linking

        started = linking.start_site_link(member)
        webhook.message(f"/start {started.token}", uid=555, username="wendy_m")
        method, params = only(bot_api)
        assert method == "sendMessage" and params["chat_id"] == 555
        assert member.display_name in params["text"] and "<code>" in params["text"]

    def test_a_block_is_recorded_and_not_answered(self, webhook, bot_api, member, link):
        account = link(member, MEMBER)
        update = {
            "update_id": 9001,
            "my_chat_member": {
                "from": {"id": MEMBER},
                "chat": {"id": MEMBER, "type": "private"},
                "new_chat_member": {"status": "kicked"},
            },
        }
        assert webhook.post(update).status_code == 200
        account.refresh_from_db()
        assert account.can_message is False and bot_api.calls == []

    def test_a_repeated_update_is_handled_once(self, webhook, bot_api, member, link):
        link(member, MEMBER)
        update = message_update(4242, "/help")
        assert webhook.post(update).status_code == 200
        assert webhook.post(update).status_code == 200
        assert len(bot_api.calls) == 1
        assert SeenUpdate.objects.filter(update_id=4242).count() == 1

    def test_an_account_that_sends_too_much_is_slowed_down_in_silence(
        self, webhook, bot_api, settings
    ):
        settings.TELEGRAM_RATE_LIMIT_PER_MINUTE = 3
        statuses = [webhook.message("hello", uid=999).status_code for _ in range(6)]
        assert statuses == [200] * 6  # never a 429: Telegram would send them all again
        assert len(bot_api.calls) == 3
        webhook.message("hello", uid=998)
        assert len(bot_api.calls) == 4  # another account has its own allowance

    def test_the_handling_is_the_gateways_so_the_two_share_one_record_of_updates(
        self, webhook, gateway, bot_api, member, link
    ):
        link(member, MEMBER)
        update = message_update(7777, "/help")
        assert gateway.post(update).json()["actions"]
        assert webhook.post(update).status_code == 200
        assert bot_api.calls == []  # already handled, whoever handled it first

    def test_every_response_says_not_to_cache(self, webhook, client):
        for response in (
            webhook.message("/help"),
            webhook.message("/help", secret="wrong"),
            webhook.post(b"not json"),
            client.get(WEBHOOK),
        ):
            assert response["Cache-Control"] == "no-store"


class TestReplyFailuresDoNotUndoTheWork:
    def test_a_bot_api_failure_is_a_200_and_the_update_stays_handled(
        self, webhook, bot_api, member, link
    ):
        """The reply is at most once: the work is done and recorded, a failed reply is logged."""
        link(member, MEMBER)
        bot_api.refuse("sendMessage", 500, "Internal Server Error")
        update = message_update(6001, "/help")
        assert webhook.post(update).status_code == 200
        assert SeenUpdate.objects.filter(update_id=6001).exists()
        assert webhook.post(update).status_code == 200  # Telegram's retry
        assert len(bot_api.calls) == 1  # not answered a second time

    @pytest.mark.django_db(transaction=True)
    def test_the_replies_are_sent_after_the_transaction_has_committed(
        self, webhook, bot_api, member, link
    ):
        link(member, MEMBER)
        seen = []

        def reply_is_sent(request):
            seen.append(
                {
                    "in_a_transaction": connection.in_atomic_block,
                    "recorded": SeenUpdate.objects.filter(update_id=6101).exists(),
                }
            )
            return 200, {}, '{"ok": true, "result": true}'

        bot_api.call_back("sendMessage", reply_is_sent)
        assert webhook.post(message_update(6101, "/help")).status_code == 200
        assert seen == [{"in_a_transaction": False, "recorded": True}]


class TestABugInTheHandler:
    SECRETS = f"PRIVATE-WORDS {BOT_TOKEN} {WEBHOOK_SECRET}"

    def test_it_is_a_200_and_the_person_is_told_once_a_minute(
        self, webhook, bot_api, member, link, caplog
    ):
        link(member, MEMBER)
        with (
            caplog.at_level(logging.DEBUG),
            mock.patch.object(dispatch, "handle", side_effect=RuntimeError(self.SECRETS)),
            freeze_time("2026-12-17 10:00:10") as clock,
        ):
            assert webhook.message("something private").status_code == 200
            assert bot_api.calls == [
                ("sendMessage", {"chat_id": MEMBER, "text": replies.ERROR_TEXT})
            ]
            clock.move_to("2026-12-17 10:00:40")
            assert webhook.message("again").status_code == 200
            assert len(bot_api.calls) == 1  # not twice in a minute
            clock.move_to("2026-12-17 10:01:20")
            assert webhook.message("and again").status_code == 200
            assert len(bot_api.calls) == 2
        assert not SeenUpdate.objects.exists()  # none of them was recorded as handled
        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 3 and all("RuntimeError at" in r.getMessage() for r in errors)

    def test_the_log_holds_neither_the_secrets_nor_what_was_typed(
        self, webhook, bot_api, member, link, caplog
    ):
        link(member, MEMBER)
        with (
            caplog.at_level(logging.DEBUG),
            mock.patch.object(dispatch, "handle", side_effect=RuntimeError(self.SECRETS)),
        ):
            webhook.message("a-very-private-sentence")
        assert BOT_TOKEN not in caplog.text and WEBHOOK_SECRET not in caplog.text
        assert "PRIVATE" not in caplog.text and "private-sentence" not in caplog.text
        assert "webhook failed handling a message update" in caplog.text

    def test_the_update_is_not_recorded_so_a_retry_is_handled(self, webhook, bot_api, member, link):
        link(member, MEMBER)
        update = message_update(6201, "/help")
        with mock.patch.object(dispatch, "handle", side_effect=RuntimeError("boom")):
            assert webhook.post(update).status_code == 200
        assert not SeenUpdate.objects.exists()
        bot_api.rsps.calls.reset()
        assert webhook.post(update).status_code == 200  # Telegram sends it again
        method, params = only(bot_api)
        assert method == "sendMessage" and "/loans" in params["text"]

    def test_a_button_press_that_fails_gets_no_extra_message(self, webhook, bot_api, member, link):
        link(member, MEMBER)
        with mock.patch.object(dispatch, "handle", side_effect=RuntimeError("boom")):
            assert webhook.press("v:l:1").status_code == 200
        assert bot_api.calls == []

    def test_a_failure_to_tell_them_is_still_a_200(self, webhook, bot_api, member, link, caplog):
        link(member, MEMBER)
        bot_api.answer("sendMessage", body=requests.ConnectionError(f"cannot reach {BOT_API}"))
        with (
            caplog.at_level(logging.DEBUG),
            mock.patch.object(dispatch, "handle", side_effect=RuntimeError("boom")),
        ):
            assert webhook.message("hello").status_code == 200
        assert BOT_TOKEN not in caplog.text

    def test_the_notice_has_its_own_limit_and_never_uses_the_updates(
        self, webhook, bot_api, member, link
    ):
        link(member, MEMBER)
        with mock.patch.object(dispatch, "handle", side_effect=RuntimeError("boom")):
            webhook.message("hello")
        keys = set(RateCounter.objects.values_list("key", flat=True))
        assert keys == {f"telegram:update:{MEMBER}", f"telegram:error:{MEMBER}"}


class TestSwitchedOff:
    """The kill switch: the bot says so to a person who is waiting, once a minute, and nothing else
    happens (no record, no counting, no handling)."""

    @pytest.fixture(autouse=True)
    def off(self, settings):
        settings.TELEGRAM_ENABLED = False

    def test_a_person_who_writes_is_told_once_and_nothing_else_happens(
        self, webhook, bot_api, member, link
    ):
        link(member, MEMBER)
        with (
            mock.patch.object(dispatch, "handle") as handle,
            freeze_time("2026-12-17 10:00:10") as clock,
        ):
            assert webhook.message("/loans").status_code == 200
            assert bot_api.calls == [("sendMessage", {"chat_id": MEMBER, "text": replies.OFF_TEXT})]
            assert replies.OFF_TEXT == "The Logistics Tracker bot is switched off at the moment."
            clock.move_to("2026-12-17 10:00:50")
            webhook.message("/loans")
            webhook.press("v:l:1")
            assert len(bot_api.calls) == 1  # not again within the minute
            clock.move_to("2026-12-17 10:01:05")
            webhook.message("/loans")
            assert len(bot_api.calls) == 2
        handle.assert_not_called()
        assert not SeenUpdate.objects.exists()
        assert set(RateCounter.objects.values_list("key", flat=True)) == {f"telegram:off:{MEMBER}"}

    def test_every_chat_has_its_own_minute(self, webhook, bot_api):
        webhook.message("hi", uid=901)
        webhook.message("hi", uid=902)
        webhook.message("hi", uid=901)
        assert [params["chat_id"] for _, params in bot_api.calls] == [901, 902]

    def test_a_button_press_is_told_too(self, webhook, bot_api):
        webhook.press("v:l:1", uid=903)
        assert bot_api.texts == [replies.OFF_TEXT]

    def test_a_block_a_group_and_a_malformed_update_are_not_answered(self, webhook, bot_api):
        webhook.post(
            {
                "update_id": 9101,
                "my_chat_member": {
                    "from": {"id": 904},
                    "chat": {"id": 904, "type": "private"},
                    "new_chat_member": {"status": "kicked"},
                },
            }
        )
        group = message_update(9102, "hi")
        group["message"]["chat"] = {"id": -7, "type": "group"}
        webhook.post(group)
        webhook.post(b"not json")
        webhook.post({"update_id": "x", "message": {}})
        assert bot_api.calls == []

    def test_a_wrong_secret_is_still_a_401_and_not_a_notice(self, webhook, bot_api):
        assert webhook.message("hi", secret="wrong").status_code == 401
        assert bot_api.calls == []

    def test_a_failure_to_say_it_is_still_a_200(self, webhook, bot_api, caplog):
        bot_api.refuse("sendMessage", 403, "Forbidden: bot was blocked by the user")
        with caplog.at_level(logging.DEBUG):
            assert webhook.message("hi").status_code == 200
        assert "403" in caplog.text and BOT_TOKEN not in caplog.text

    def test_nothing_is_said_without_a_token_either(self, webhook, settings, bot_api):
        settings.TELEGRAM_BOT_TOKEN = ""
        assert webhook.message("hi").status_code == 503

    def test_switching_it_back_on_gives_the_person_their_full_allowance(
        self, webhook, bot_api, settings, member, link
    ):
        link(member, MEMBER)
        for _ in range(5):
            webhook.message("hi")  # the notices were not charged to the update's own bucket
        settings.TELEGRAM_ENABLED = True
        settings.TELEGRAM_RATE_LIMIT_PER_MINUTE = 2
        bot_api.rsps.calls.reset()
        for _ in range(3):
            webhook.message("/help")
        assert len(bot_api.calls) == 2


class TestAnAccountThatIsDeactivated:
    def test_the_person_is_told_so_through_the_bot_api(self, webhook, bot_api, member, link):
        link(member, MEMBER)
        member.is_active = False
        member.save()
        webhook.message("/loans")
        assert "not active" in only(bot_api)[1]["text"]


def test_a_telegram_account_is_unaffected_by_a_refused_reply(webhook, bot_api, member, link):
    """A 403 on a reply (the person blocked the bot a moment ago) is logged, nothing more: the
    `my_chat_member` update is what records it."""
    account = link(member, MEMBER)
    bot_api.refuse("sendMessage", 403, "Forbidden: bot was blocked by the user")
    assert webhook.message("/help").status_code == 200
    assert TelegramAccount.objects.get(pk=account.pk).can_message is True
