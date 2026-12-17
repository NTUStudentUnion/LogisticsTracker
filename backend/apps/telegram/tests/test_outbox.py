"""Queueing and delivering Telegram messages: the Bot API is stubbed with `responses`; nothing here
reaches Telegram."""

import json
import logging
from datetime import timedelta
from unittest import mock

import pytest
import requests
import responses
from django.utils import timezone

from apps.telegram import botapi, outbox
from apps.telegram.logfilters import REMOVED, RedactBotTokens, redact
from apps.telegram.models import TelegramAccount, TelegramMessage

from .conftest import BOT_TOKEN

pytestmark = pytest.mark.django_db

SEND = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"


def queued(chat_id=111, text="hello", **extra):
    return outbox.queue(chat_id, text, event="test.event", **extra)


class TestQueueing:
    def test_a_message_is_queued_and_the_worker_is_asked_to_start(self):
        with mock.patch("apps.telegram.outbox.trigger.start_worker_after_commit") as start:
            message = queued(buttons=[[{"text": "View", "url": "https://x.example"}]])
        assert message.status == "pending" and message.buttons[0][0]["text"] == "View"
        start.assert_called_once()

    def test_nothing_is_queued_while_the_bot_is_off(self, settings):
        settings.TELEGRAM_ENABLED = False
        assert queued() is None
        assert not TelegramMessage.objects.exists()

    def test_the_same_dedupe_key_is_queued_once(self):
        assert queued(dedupe_key="loan.due_soon|1|7") is not None
        assert queued(dedupe_key="loan.due_soon|1|7") is None
        assert TelegramMessage.objects.count() == 1

    def test_a_very_long_text_is_cut_to_what_telegram_accepts(self):
        cut = queued(text="x" * 9000).text
        assert outbox.MAX_TEXT < len(cut) <= 4096 and cut.endswith("…")


class TestDelivering:
    @responses.activate
    def test_a_message_is_sent_as_html_with_its_buttons(self):
        responses.add(responses.POST, SEND, json={"ok": True, "result": {"message_id": 5}})
        queued(text="<b>Hi</b>", buttons=[[{"text": "Approve", "callback_data": "a:l:1:approve"}]])
        assert outbox.deliver_pending() == 1
        sent = json.loads(responses.calls[0].request.body)
        assert sent["chat_id"] == 111 and sent["parse_mode"] == "HTML"
        assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "a:l:1:approve"
        message = TelegramMessage.objects.get()
        assert message.status == "sent" and message.attempts == 1 and message.sent_at

    @responses.activate
    def test_reminders_and_the_digest_arrive_silently_and_the_urgent_ones_do_not(self):
        responses.add(responses.POST, SEND, json={"ok": True, "result": {"message_id": 5}})
        for event in ("loan.due_soon", "loan.due_today", "storage.removal_reminder", "ops.digest"):
            outbox.queue(111, "quiet", event=event)
        for event in ("loan.overdue", "loan.approved", "stock.low", "loan.request_received"):
            outbox.queue(111, "loud", event=event)
        assert outbox.deliver_pending(limit=10) == 8
        sent = [json.loads(call.request.body) for call in responses.calls]
        silent = [body["text"] for body in sent if body.get("disable_notification")]
        assert silent == ["quiet"] * 4
        assert all("disable_notification" not in body for body in sent if body["text"] == "loud")

    @responses.activate
    def test_nothing_is_sent_while_the_bot_is_off(self, settings):
        queued()
        settings.TELEGRAM_ENABLED = False
        assert outbox.deliver_pending() == 0
        assert len(responses.calls) == 0
        assert TelegramMessage.objects.get().status == "pending"

    @responses.activate
    def test_a_blocked_bot_is_final_and_marks_the_person_unreachable(self, member, link):
        account = link(member, 111)
        responses.add(
            responses.POST,
            SEND,
            status=403,
            json={"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked"},
        )
        queued()
        outbox.deliver_pending()
        message = TelegramMessage.objects.get()
        assert message.status == "failed" and "blocked" in message.last_error
        account.refresh_from_db()
        assert account.can_message is False

    @responses.activate
    def test_a_chat_that_was_never_opened_is_final_too(self, member, link):
        account = link(member, 111)
        responses.add(
            responses.POST,
            SEND,
            status=400,
            json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"},
        )
        queued()
        outbox.deliver_pending()
        assert TelegramMessage.objects.get().status == "failed"
        account.refresh_from_db()
        assert account.can_message is False

    @responses.activate
    def test_a_later_success_makes_the_person_reachable_again(self, member, link):
        account = link(member, 111)
        TelegramAccount.objects.filter(pk=account.pk).update(can_message=False)
        responses.add(responses.POST, SEND, json={"ok": True, "result": {}})
        queued()
        outbox.deliver_pending()
        account.refresh_from_db()
        assert account.can_message is True

    @responses.activate
    def test_flood_control_waits_as_long_as_telegram_says(self):
        responses.add(
            responses.POST,
            SEND,
            status=429,
            json={
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 42},
            },
        )
        queued()
        before = timezone.now()
        outbox.deliver_pending()
        message = TelegramMessage.objects.get()
        assert message.status == "pending"
        wait = message.next_attempt_at - before
        assert timedelta(seconds=40) < wait < timedelta(seconds=50)

    @responses.activate
    def test_a_message_rate_limited_until_its_budget_is_spent_is_failed_and_logged(self, caplog):
        """Twice the usual attempts are allowed for flood control; when they run out the message is
        lost, which must show in the log (naming the message and the count, never its text)."""
        responses.add(
            responses.POST,
            SEND,
            status=429,
            json={
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 1},
            },
        )
        message = queued(chat_id=987654321, text="the secret note about the loan")
        budget = outbox.MAX_ATTEMPTS * 2
        with caplog.at_level(logging.DEBUG):
            for attempt in range(1, budget):
                TelegramMessage.objects.update(next_attempt_at=timezone.now())
                outbox.deliver_pending()
                message.refresh_from_db()
                assert message.status == "pending" and message.attempts == attempt
            assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
            TelegramMessage.objects.update(next_attempt_at=timezone.now())
            outbox.deliver_pending()
        message.refresh_from_db()
        assert message.status == "failed" and message.attempts == budget
        gave_up = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(gave_up) == 1
        line = gave_up[0].getMessage()
        assert f"message {message.pk} " in line and f"after {budget} attempts" in line
        assert "rate limiting" in line
        assert "secret note" not in caplog.text and "987654321" not in caplog.text
        assert BOT_TOKEN not in caplog.text

    @responses.activate
    @pytest.mark.parametrize("code", [401, 404])
    def test_a_refused_token_is_a_setup_problem_so_messages_wait_instead_of_failing(self, code):
        responses.add(
            responses.POST,
            SEND,
            status=code,
            json={"ok": False, "error_code": code, "description": "Unauthorized"},
        )
        first, second = queued(), queued(chat_id=222)
        assert outbox.deliver_pending() == 1  # the pass stops: the next would be refused too
        assert len(responses.calls) == 1
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.status == "pending" and first.attempts == 0
        assert first.next_attempt_at > timezone.now()
        assert second.status == "pending" and second.attempts == 0

    @responses.activate
    def test_a_token_refused_for_hours_never_fails_the_messages(self):
        """A token revoked over a weekend must not use up every message's six attempts."""
        responses.add(
            responses.POST,
            SEND,
            status=401,
            json={"ok": False, "error_code": 401, "description": "Unauthorized"},
        )
        message = queued()
        for _ in range(outbox.MAX_ATTEMPTS * 3):
            TelegramMessage.objects.update(next_attempt_at=timezone.now())
            outbox.deliver_pending()
        message.refresh_from_db()
        assert message.status == "pending" and message.attempts == 0
        assert "401" in message.last_error

    @responses.activate
    def test_a_message_telegram_will_never_accept_is_final(self):
        responses.add(
            responses.POST,
            SEND,
            status=400,
            json={"ok": False, "error_code": 400, "description": "Bad Request: can't parse"},
        )
        queued()
        outbox.deliver_pending()
        assert TelegramMessage.objects.get().status == "failed"

    @responses.activate
    def test_telegrams_own_trouble_is_retried_with_a_growing_delay_then_given_up(self):
        responses.add(responses.POST, SEND, status=502, body="<html>bad gateway</html>")
        queued()
        for attempt in range(1, outbox.MAX_ATTEMPTS):
            outbox.deliver_pending()
            message = TelegramMessage.objects.get()
            assert message.status == "pending" and message.attempts == attempt
            TelegramMessage.objects.update(next_attempt_at=timezone.now())
        outbox.deliver_pending()
        assert TelegramMessage.objects.get().status == "failed"

    @responses.activate
    def test_a_connection_failure_never_puts_the_token_in_the_error(self, caplog):
        responses.add(
            responses.POST, SEND, body=requests.ConnectionError(f"failed to reach {SEND}")
        )
        queued()
        with caplog.at_level(logging.DEBUG):
            outbox.deliver_pending()
        message = TelegramMessage.objects.get()
        assert message.status == "pending" and "ConnectionError" in message.last_error
        assert BOT_TOKEN not in message.last_error
        assert BOT_TOKEN not in caplog.text

    @responses.activate
    def test_a_crash_is_recorded_and_the_rest_still_go_out(self):
        responses.add(responses.POST, SEND, json={"ok": True, "result": {}})
        first = queued(text="first")
        second = queued(text="second")
        real = botapi.send_message

        def crash_once(chat_id, text, buttons=None, **options):
            if text == "first":
                raise ValueError("boom " + BOT_TOKEN)
            return real(chat_id, text, buttons, **options)

        with (
            mock.patch("apps.telegram.outbox.botapi.send_message", crash_once),
            pytest.raises(outbox.DeliveryError),
        ):
            outbox.deliver_pending()
        first.refresh_from_db()
        second.refresh_from_db()
        assert second.status == "sent"
        assert first.attempts == 1 and "ValueError" in first.last_error
        assert BOT_TOKEN not in first.last_error

    def test_without_a_token_messages_wait_untouched_and_the_log_says_why(self, settings, caplog):
        """No attempt is spent while nothing can be sent: a message queued before the token was
        added is still fresh when it is."""
        settings.TELEGRAM_BOT_TOKEN = ""
        queued()
        with caplog.at_level(logging.WARNING):
            for _ in range(10):
                assert outbox.deliver_pending() == 0
        message = TelegramMessage.objects.get()
        assert message.status == "pending" and message.attempts == 0
        assert "TELEGRAM_BOT_TOKEN is not set" in caplog.text


class TestTheTokenNeverLeaks:
    def test_redact_removes_a_token_in_an_address_and_a_bare_one(self):
        assert redact(f"POST {SEND}") == f"POST https://api.telegram.org/{REMOVED}/sendMessage"
        assert redact(f"token {BOT_TOKEN}") == f"token {REMOVED}"
        assert redact("12:34 is not a token") == "12:34 is not a token"

    def test_the_filter_scrubs_a_message_and_a_traceback(self):
        try:
            raise RuntimeError(f"cannot call {SEND}")
        except RuntimeError:
            import sys

            record = logging.LogRecord(
                "x", logging.ERROR, __file__, 1, "failed for %s", (BOT_TOKEN,), sys.exc_info()
            )
        assert RedactBotTokens().filter(record)
        text = logging.Formatter("%(message)s").format(record)
        assert BOT_TOKEN not in text and REMOVED in text

    def test_a_malformed_logging_call_is_left_to_the_handler_not_raised(self, capsys):
        """The filter runs outside the handler's own error guard: raising there would turn a typo
        in any log call, anywhere, into an exception for the code that logged."""
        handler = logging.StreamHandler()
        handler.addFilter(RedactBotTokens())
        log = logging.getLogger("apps.telegram.tests.malformed")
        log.addHandler(handler)
        log.propagate = False
        try:
            log.warning("%s and %s", "only one argument")  # must not raise
        finally:
            log.removeHandler(handler)
            log.propagate = True
        assert "Logging error" in capsys.readouterr().err

    def test_the_filter_is_on_the_handlers_that_write_logs(self, settings):
        from django.conf import settings as django_settings

        handlers = django_settings.LOGGING["handlers"]
        assert "redact_telegram" in handlers["console"]["filters"]
        assert "redact_telegram" in handlers["django.server"]["filters"]
