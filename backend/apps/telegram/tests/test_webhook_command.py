"""`manage.py telegram_webhook set | info | delete`: the operator's side of the webhook.

The Bot API is stubbed with `responses`; nothing here reaches Telegram. What is checked is what
Telegram would be sent (the address, the secret, the update types, the connections), what the
operator is told, and that neither the bot token nor the webhook secret is ever printed.
"""

import json
import re
from io import StringIO
from pathlib import Path

import pytest
import requests
import responses
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.telegram import dispatch, updates, webhook

from .conftest import BOT_API, BOT_TOKEN, WEBHOOK, WEBHOOK_SECRET

pytestmark = pytest.mark.django_db

SITE = "https://logistics.example.org"
OURS = SITE + "/api/telegram/webhook"
ROOT = Path(__file__).resolve().parents[4]
HANDLERS = ROOT / "telegram-bot" / "tgcloud" / "handlers"


class Run:
    """One run of the command: what it printed, what it raised, and what Telegram was sent."""

    def __init__(self, rsps) -> None:
        self.rsps = rsps
        self.out = StringIO()
        self.error: CommandError | None = None

    def __call__(self, *args):
        try:
            call_command("telegram_webhook", *args, stdout=self.out, stderr=self.out)
        except CommandError as exc:
            self.error = exc
        return self

    @property
    def printed(self) -> str:
        return self.out.getvalue()

    @property
    def everything(self) -> str:
        """Everything the operator could see: what was printed and the error."""
        return self.printed + (str(self.error) if self.error else "")

    @property
    def calls(self) -> list[tuple[str, dict]]:
        return [
            (call.request.url.rsplit("/", 1)[1], json.loads(call.request.body or b"{}"))
            for call in self.rsps.calls
        ]


@pytest.fixture
def run():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        for method in ("setWebhook", "deleteWebhook"):
            rsps.add(responses.POST, BOT_API + method, json={"ok": True, "result": True})
        rsps.add(
            responses.POST,
            BOT_API + "getWebhookInfo",
            json={"ok": True, "result": {"url": "", "pending_update_count": 0}},
        )
        yield Run(rsps)


def info_says(run, **info):
    run.rsps.upsert(responses.POST, BOT_API + "getWebhookInfo", json={"ok": True, "result": info})


class TestSet:
    def test_it_sends_this_sites_address_the_secret_and_the_updates_the_bot_handles(self, run):
        run("set")
        assert run.error is None
        assert run.calls == [
            (
                "setWebhook",
                {
                    "url": OURS,
                    "secret_token": WEBHOOK_SECRET,
                    "allowed_updates": ["message", "callback_query", "my_chat_member"],
                    "max_connections": 4,
                },
            )
        ]

    def test_the_secret_it_sends_is_one_telegram_takes_and_the_one_the_site_checks(
        self, run, client
    ):
        run("set")
        (_, sent) = run.calls[0]
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,256}", sent["secret_token"])
        # Whatever Telegram is given is what Telegram sends back in its header, and is accepted.
        response = client.post(
            WEBHOOK,
            data=b'{"update_id": 1, "poll": {}}',
            content_type="application/json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=sent["secret_token"],
        )
        assert response.status_code == 200

    def test_the_address_is_the_public_address_plus_the_webhook_path(self, run, settings):
        settings.PUBLIC_BASE_URL = "https://tracker.ntusu.example"
        run("set")
        assert run.calls[0][1]["url"] == "https://tracker.ntusu.example/api/telegram/webhook"
        assert webhook.PATH == "/api/telegram/webhook"

    def test_pending_updates_are_kept_unless_asked_to_drop_them(self, run):
        run("set")
        assert "drop_pending_updates" not in run.calls[0][1]
        assert "thrown away" not in run.printed
        run("set", "--drop-pending")
        assert run.calls[1][1]["drop_pending_updates"] is True
        assert "thrown away" in run.printed

    @pytest.mark.parametrize("number", ["1", "4", "40", "100"])
    def test_the_number_of_connections_can_be_chosen(self, run, number):
        run("set", "--max-connections", number)
        assert run.calls[0][1]["max_connections"] == int(number)

    @pytest.mark.parametrize("number", ["0", "101", "-1", "many", "4.5", "²", "", "9" * 5000])
    def test_a_number_of_connections_outside_one_to_a_hundred_is_refused(self, run, number):
        run("set", "--max-connections", number)
        assert run.error is not None and "--max-connections" in str(run.error)
        assert run.calls == []

    def test_it_says_what_was_done_and_how_to_go_back(self, run):
        run("set")
        assert OURS in run.printed
        assert "message, callback_query, my_chat_member" in run.printed
        assert "npx tgcloud webhook sync" in run.printed
        assert "has one webhook" in run.printed

    def test_it_refuses_a_site_that_is_not_https_and_asks_nothing_of_telegram(self, run, settings):
        settings.PUBLIC_BASE_URL = "http://localhost:5173"
        run("set")
        assert "not https" in str(run.error) and "--allow-http" in str(run.error)
        assert run.calls == []

    def test_a_tunnel_in_development_can_be_tried_with_an_explicit_flag(self, run, settings):
        settings.PUBLIC_BASE_URL = "http://localhost:5173"
        run("set", "--allow-http")
        assert run.error is None
        assert run.calls[0][1]["url"] == "http://localhost:5173/api/telegram/webhook"

    def test_it_refuses_with_no_secret_and_asks_nothing_of_telegram(self, run, settings):
        settings.TELEGRAM_WEBHOOK_SECRET = ""
        settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = WEBHOOK_SECRET  # the previous one is not given
        run("set")
        assert "TELEGRAM_WEBHOOK_SECRET is not set" in str(run.error)
        assert run.calls == []
        assert WEBHOOK_SECRET not in run.everything

    def test_it_sends_the_current_secret_never_the_previous_one(self, run, settings):
        settings.TELEGRAM_WEBHOOK_SECRET = "the-new-secret-" + "n" * 40
        settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = WEBHOOK_SECRET
        run("set")
        assert run.calls[0][1]["secret_token"] == settings.TELEGRAM_WEBHOOK_SECRET


class TestInfo:
    def test_a_webhook_that_points_at_this_site(self, run):
        info_says(
            run,
            url=OURS,
            pending_update_count=3,
            max_connections=4,
            allowed_updates=["message", "callback_query", "my_chat_member"],
        )
        run("info")
        assert run.error is None and run.calls == [("getWebhookInfo", {})]
        assert f"points at this site's /api/telegram/webhook: {OURS}" in run.printed
        assert "Pending updates: 3" in run.printed
        assert "Update types: message, callback_query, my_chat_member" in run.printed
        assert "Connections: up to 4" in run.printed
        assert "Last error: none" in run.printed

    def test_a_webhook_that_points_somewhere_else_names_only_the_host(self, run):
        elsewhere = "https://serverless.example.net/bots/12345/hook-9f8e7d6c5b4a"
        info_says(run, url=elsewhere, pending_update_count=0)
        run("info")
        assert "somewhere else" in run.printed and "serverless.example.net" in run.printed
        assert "Telegram Serverless" in run.printed
        # The rest of another service's address could be an identifier that is not ours to print.
        assert "hook-9f8e7d6c5b4a" not in run.printed and "12345" not in run.printed

    def test_no_webhook(self, run):
        run("info")
        assert "No webhook is set" in run.printed

    def test_the_last_error_is_shown_with_its_time(self, run):
        info_says(
            run,
            url=OURS,
            pending_update_count=12,
            last_error_date=1766052600,  # 18 Dec 2025, 10:10am UTC
            last_error_message="Wrong response from the webhook: 401 Unauthorized",
        )
        run("info")
        said = "Last error: 18 Dec 2025, 10:10am UTC: Wrong response from the webhook: 401"
        assert said in run.printed

    def test_a_missing_or_odd_error_time_does_not_break_it(self, run):
        info_says(run, url=OURS, last_error_message="x", last_error_date="soon")
        run("info")
        assert run.error is None and "Last error: unknown: x" in run.printed

    def test_without_a_list_of_update_types_it_says_so(self, run):
        info_says(run, url=OURS)
        run("info")
        assert "Telegram's default set" in run.printed

    def test_an_address_with_a_trailing_slash_is_still_this_site(self, run):
        info_says(run, url=OURS + "/")
        run("info")
        assert "points at this site" in run.printed

    def test_a_token_in_what_telegram_says_is_never_printed(self, run):
        info_says(run, url=OURS, last_error_message=f"bad request to bot{BOT_TOKEN}/x")
        run("info")
        assert BOT_TOKEN not in run.printed and "[telegram-token-removed]" in run.printed

    def test_an_answer_that_is_not_what_it_should_be(self, run):
        run.rsps.upsert(responses.POST, BOT_API + "getWebhookInfo", json={"ok": True, "result": []})
        run("info")
        assert "unexpected" in str(run.error)


class TestDelete:
    def test_it_removes_the_webhook(self, run):
        run("delete")
        assert run.error is None and run.calls == [("deleteWebhook", {})]
        assert "Webhook removed" in run.printed and "npx tgcloud webhook sync" in run.printed

    def test_pending_updates_can_be_dropped_with_it(self, run):
        run("delete", "--drop-pending")
        assert run.calls == [("deleteWebhook", {"drop_pending_updates": True})]

    def test_it_takes_no_options_of_set(self, run):
        run("delete", "--max-connections", "4")
        assert run.error is not None and run.calls == []


class TestWhatGoesWrong:
    @pytest.mark.parametrize("action", ["set", "info", "delete"])
    def test_without_a_bot_token_it_says_so_plainly_and_asks_nothing_of_telegram(
        self, run, settings, action
    ):
        settings.TELEGRAM_BOT_TOKEN = ""
        run(action)
        assert "TELEGRAM_BOT_TOKEN is not set" in str(run.error)
        assert "@BotFather" in str(run.error)
        assert run.calls == []

    @pytest.mark.parametrize("action", ["set", "info", "delete"])
    def test_a_token_telegram_refuses_is_named_without_being_printed(self, run, action):
        for method in ("setWebhook", "getWebhookInfo", "deleteWebhook"):
            run.rsps.upsert(
                responses.POST,
                BOT_API + method,
                status=401,
                json={"ok": False, "error_code": 401, "description": "Unauthorized"},
            )
        run(action)
        assert "error 401" in str(run.error) and "TELEGRAM_BOT_TOKEN" in str(run.error)
        assert BOT_TOKEN not in run.everything

    def test_a_refusal_of_the_address_is_passed_on(self, run):
        run.rsps.upsert(
            responses.POST,
            BOT_API + "setWebhook",
            status=400,
            json={
                "ok": False,
                "error_code": 400,
                "description": "Bad Request: bad webhook: HTTPS url must be provided for webhook",
            },
        )
        run("set")
        assert "Telegram refused setWebhook (error 400)" in str(run.error)
        assert "HTTPS url must be provided" in str(run.error)
        assert WEBHOOK_SECRET not in run.everything

    def test_a_token_in_what_telegram_says_is_never_in_the_error_either(self, run):
        run.rsps.upsert(
            responses.POST,
            BOT_API + "setWebhook",
            status=400,
            json={"ok": False, "error_code": 400, "description": f"odd: bot{BOT_TOKEN}"},
        )
        run("set")
        assert BOT_TOKEN not in run.everything

    @pytest.mark.parametrize("action", ["set", "info", "delete"])
    def test_no_answer_at_all_is_an_error_that_says_so_without_the_address(self, run, action):
        for method in ("setWebhook", "getWebhookInfo", "deleteWebhook"):
            run.rsps.upsert(
                responses.POST,
                BOT_API + method,
                body=requests.ConnectionError(f"cannot reach {BOT_API}{method}"),
            )
        run(action)
        assert "Could not get an answer from Telegram" in str(run.error)
        assert BOT_TOKEN not in run.everything and "api.telegram.org" not in run.everything

    def test_an_error_has_no_chained_cause_that_could_carry_the_token(self, run):
        run.rsps.upsert(
            responses.POST, BOT_API + "setWebhook", body=requests.ConnectionError(BOT_API)
        )
        run("set")
        assert run.error.__cause__ is None

    def test_an_action_is_required_and_must_be_one_of_the_three(self, run):
        run()
        assert run.error is not None
        run("start")
        assert run.error is not None and run.calls == []


class TestNothingSecretIsPrinted:
    @pytest.mark.parametrize(
        "args",
        [("set",), ("set", "--drop-pending"), ("info",), ("delete",), ("set", "--allow-http")],
    )
    def test_neither_the_token_nor_the_secret_is_ever_in_what_the_operator_sees(self, run, args):
        info_says(run, url=OURS, pending_update_count=1)
        run(*args)
        assert BOT_TOKEN not in run.everything and WEBHOOK_SECRET not in run.everything
        assert BOT_TOKEN.split(":")[1] not in run.everything


class TestTheUpdateTypes:
    def test_they_are_the_three_the_bot_handles(self):
        assert webhook.ALLOWED_UPDATES == ("message", "callback_query", "my_chat_member")

    @pytest.mark.skipif(not HANDLERS.is_dir(), reason="telegram-bot/ is not mounted here")
    def test_they_are_the_handlers_of_the_serverless_bot(self):
        handlers = {path.stem for path in HANDLERS.glob("*.js")}
        assert handlers == set(webhook.ALLOWED_UPDATES)

    @pytest.mark.parametrize("kind", webhook.ALLOWED_UPDATES)
    def test_and_the_gateways_parser_takes_each_of_them(self, kind):
        samples = {
            "message": {
                "message": {
                    "message_id": 1,
                    "text": "hi",
                    "from": {"id": 9},
                    "chat": {"id": 9, "type": "private"},
                }
            },
            "callback_query": {
                "callback_query": {
                    "id": "c",
                    "data": "d",
                    "from": {"id": 9},
                    "message": {"message_id": 1, "chat": {"id": 9, "type": "private"}},
                }
            },
            "my_chat_member": {
                "my_chat_member": {
                    "from": {"id": 9},
                    "chat": {"id": 9, "type": "private"},
                    "new_chat_member": {"status": "kicked"},
                }
            },
        }
        assert updates.parse({"update_id": 1, **samples[kind]}) is not None


class TestCommands:
    """`commands set` tells Telegram the menu for private chats; `commands show` reads it back."""

    @pytest.fixture
    def menu(self, run):
        run.rsps.add(responses.POST, BOT_API + "setMyCommands", json={"ok": True, "result": True})
        run.rsps.add(responses.POST, BOT_API + "getMyCommands", json={"ok": True, "result": []})
        return run

    def test_set_sends_the_menu_for_private_chats(self, menu):
        menu("commands", "set")
        assert menu.error is None
        ((method, body),) = menu.calls
        assert method == "setMyCommands"
        assert body["scope"] == {"type": "all_private_chats"}
        assert [c["command"] for c in body["commands"]] == [n for n, _ in dispatch.BOT_COMMANDS]
        assert "Set 12 commands" in menu.printed

    def test_it_touches_no_webhook(self, menu):
        menu("commands", "set")
        assert all(method not in ("setWebhook", "deleteWebhook") for method, _ in menu.calls)

    def test_show_reads_the_menu_back(self, menu):
        menu.rsps.replace(
            responses.POST,
            BOT_API + "getMyCommands",
            json={"ok": True, "result": [{"command": "loans", "description": "Your open loans"}]},
        )
        menu("commands", "show")
        assert menu.calls == [("getMyCommands", {"scope": {"type": "all_private_chats"}})]
        assert "/loans  Your open loans" in menu.printed

    def test_show_says_so_when_there_is_no_menu(self, menu):
        menu("commands", "show")
        assert "offers no commands" in menu.printed

    def test_the_menu_is_the_commands_the_bot_has_and_telegrams_lengths(self):
        names = [name for name, _ in dispatch.BOT_COMMANDS]
        assert set(names) == {c[1:] for c in dispatch.COMMANDS} - {"start", "link", "entry"}
        for name, text in dispatch.BOT_COMMANDS:
            assert re.fullmatch(r"[a-z0-9_]{1,32}", name), name  # Telegram's rule for a command
            assert 3 <= len(text) <= 256, text  # Telegram's rule for a description
