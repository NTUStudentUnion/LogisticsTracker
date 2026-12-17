"""What the site checks before it speaks, and what it does when Telegram says no.

With the Serverless bot a relay checked every action again before running it, so that a site that
was wrong (or taken over) could still only talk to the person who had just written. The webhook has
no relay: `replies.py` is that check, ported, and these tests are the relay's own cases one by one
(`telegram-bot/test/relay.test.js`) plus what running the actions adds: order, a refusal that does
not stop the rest, and logs that name a method and a code and nothing else.
"""

import logging
from unittest import mock

import pytest
import requests

from apps.accounts.models import TokenScope
from apps.telegram import botapi, dispatch, replies
from apps.telegram.render import MAX_ACTIONS, Reply

from .conftest import BOT_API, BOT_TOKEN, message_update, press_update

pytestmark = pytest.mark.django_db

CHAT = 111
SITE = "https://logistics.example.org"
OWN = {"inline_keyboard": [[{"text": "Open", "url": SITE + "/loans/1"}]]}


def send(**params):
    return {"method": "sendMessage", "params": {"chat_id": CHAT, "text": "hello", **params}}


def edit(**params):
    return {
        "method": "editMessageText",
        "params": {"chat_id": CHAT, "message_id": 7, "text": "hello", **params},
    }


def answer(**params):
    return {"method": "answerCallbackQuery", "params": {"callback_query_id": "cb1", **params}}


def check(actions, *, chat_id=CHAT, callback_id="cb1", origin=SITE):
    return replies.validate(actions, chat_id=chat_id, callback_id=callback_id, origin=origin)


def keyboard(*rows):
    return {"inline_keyboard": [list(row) for row in rows]}


def button(**fields):
    return {"text": "x", **fields}


ACCEPTED = {
    "a plain message": send(),
    "html and a link preview switched off": send(
        parse_mode="HTML", link_preview_options={"is_disabled": True}
    ),
    "callback buttons": send(reply_markup=keyboard([button(callback_data="a:l:1:approve")])),
    "a link to the site's own address": send(reply_markup=OWN),
    "the site's own address exactly": send(reply_markup=keyboard([button(url=SITE)])),
    "an empty keyboard": edit(reply_markup={"inline_keyboard": []}),
    "an edit": edit(parse_mode="HTML", reply_markup=OWN),
    "an answer": answer(),
    "an answer that shows an alert": answer(text="Done", show_alert=True),
    "the most rows and buttons": send(
        reply_markup=keyboard(
            *[[button(callback_data=f"c:{i}:{j}") for j in range(8)] for i in range(20)]
        )
    ),
    "data of exactly 64 bytes": send(reply_markup=keyboard([button(callback_data="d" * 64)])),
}

REFUSED = {
    # who it is addressed to
    "another chat": send(chat_id=222),
    "a chat id written as text": send(chat_id="111"),
    "no chat": {"method": "sendMessage", "params": {"text": "hello"}},
    "an edit in another chat": edit(chat_id=222),
    "an inline message": send(inline_message_id="abc"),
    "an edit of an inline message": edit(inline_message_id="abc"),
    "an answer to another press": answer(callback_query_id="cb2"),
    "an answer with no press": {"method": "answerCallbackQuery", "params": {}},
    # which methods
    "deleteMessage": {"method": "deleteMessage", "params": {"chat_id": CHAT, "message_id": 7}},
    "forwardMessage": {"method": "forwardMessage", "params": {"chat_id": CHAT, "text": "x"}},
    "setWebhook": {"method": "setWebhook", "params": {"url": "https://evil.example"}},
    "a method that is not text": {"method": 5, "params": {"chat_id": CHAT, "text": "x"}},
    "no method": {"params": {"chat_id": CHAT, "text": "x"}},
    "an action that is not an object": "sendMessage",
    "params that are not an object": {"method": "sendMessage", "params": [CHAT, "x"]},
    # what it carries
    "a reply to another message": send(reply_to_message_id=3),
    "entities": send(entities=[]),
    "protect_content": send(protect_content=True),
    "disable_notification": send(disable_notification=True),
    "a markdown parse mode": send(parse_mode="MarkdownV2"),
    "a parse mode that is not text": send(parse_mode=None),
    "text that is not text": send(text=5),
    "no text": {"method": "sendMessage", "params": {"chat_id": CHAT}},
    "an edit with no message": {
        "method": "editMessageText",
        "params": {"chat_id": CHAT, "text": "x"},
    },
    "an edit of message 0": edit(message_id=0),
    "an edit of a message named by text": edit(message_id="7"),
    "an edit of message True": edit(message_id=True),
    "a link preview with a url": send(link_preview_options={"url": "https://evil.example"}),
    "a link preview switched off with a number": send(link_preview_options={"is_disabled": 1}),
    "link preview options that are not an object": send(link_preview_options=True),
    "an answer with a url": answer(url="https://evil.example"),
    "an answer with a cache time": answer(cache_time=3600),
    "an alert that is not true or false": answer(show_alert="yes"),
    "an answer whose text is not text": answer(text=5),
    # buttons
    "a web app button": send(reply_markup=keyboard([button(web_app={"url": SITE})])),
    "a login url button": send(reply_markup=keyboard([button(login_url={"url": SITE})])),
    "a switch to inline button": send(reply_markup=keyboard([button(switch_inline_query="x")])),
    "a link to another site": send(reply_markup=keyboard([button(url="https://evil.example/x")])),
    "a link that only starts with the site's name": send(
        reply_markup=keyboard([button(url="https://logistics.example.org.evil.example/")])
    ),
    "a link with the site as a user name": send(
        reply_markup=keyboard([button(url="https://logistics.example.org@evil.example/")])
    ),
    "a link that is not https": send(
        reply_markup=keyboard([button(url="http://logistics.example.org/loans/1")])
    ),
    "a link and data on one button": send(
        reply_markup=keyboard([button(url=SITE, callback_data="x")])
    ),
    "a button with no text": send(reply_markup=keyboard([{"callback_data": "x"}])),
    "a button whose text is not text": send(
        reply_markup=keyboard([{"text": 5, "callback_data": "x"}])
    ),
    "a button that does nothing": send(reply_markup=keyboard([button()])),
    "a button with an extra field": send(
        reply_markup=keyboard([button(callback_data="x", pay=True)])
    ),
    "data of 65 bytes": send(reply_markup=keyboard([button(callback_data="d" * 65)])),
    "data of 33 two-byte characters": send(reply_markup=keyboard([button(callback_data="é" * 33)])),
    "data that is not text": send(reply_markup=keyboard([button(callback_data=5)])),
    "21 rows": send(reply_markup=keyboard(*[[button(callback_data=f"c:{i}")] for i in range(21)])),
    "9 buttons in a row": send(
        reply_markup=keyboard([button(callback_data=f"c:{i}") for i in range(9)])
    ),
    "a keyboard that is not a list": send(reply_markup={"inline_keyboard": "x"}),
    "a row that is not a list": send(reply_markup={"inline_keyboard": ["x"]}),
    "a reply keyboard": send(reply_markup={"keyboard": [[{"text": "x"}]]}),
    "a force reply": send(reply_markup={"inline_keyboard": [], "force_reply": True}),
    "markup that is not an object": send(reply_markup="x"),
    "markup that is null": send(reply_markup=None),
    "markup with no keyboard": send(reply_markup={}),
}


class TestWhatMayBeSaid:
    @pytest.mark.parametrize("action", ACCEPTED.values(), ids=ACCEPTED)
    def test_an_action_that_is_fine_goes_through_untouched(self, action):
        assert check([action]) == ([action], 0)

    @pytest.mark.parametrize("action", REFUSED.values(), ids=REFUSED)
    def test_an_action_that_is_not_is_refused_whole(self, action):
        assert check([action]) == ([], 1)

    def test_a_refusal_does_not_take_the_good_actions_around_it(self):
        good_first, good_last = send(text="first"), send(text="last")
        assert check([good_first, send(chat_id=222), good_last]) == ([good_first, good_last], 1)

    def test_at_most_the_limit_and_the_rest_are_counted_as_refused(self):
        actions = [send(text=str(i)) for i in range(MAX_ACTIONS + 2)]
        safe, dropped = check(actions)
        assert safe == actions[:MAX_ACTIONS] and dropped == 2

    def test_the_limit_counts_actions_not_only_good_ones(self):
        """A flood of bad actions must not push the good ones past the limit's edge."""
        actions = [send(chat_id=222)] * MAX_ACTIONS + [send(text="never reached")]
        assert check(actions) == ([], MAX_ACTIONS + 1)

    @pytest.mark.parametrize("actions", [None, {}, "x", 5])
    def test_something_that_is_not_a_list_is_nothing_to_do(self, actions):
        assert check(actions) == ([], 0)

    def test_an_answer_needs_a_press_to_answer(self):
        assert check([answer()], callback_id=None) == ([], 1)

    def test_a_link_needs_an_https_site(self):
        link = send(reply_markup=OWN)
        assert check([link], origin="") == ([], 1)
        assert check([send(reply_markup=keyboard([button(callback_data="x")]))], origin="")[1] == 0

    def test_the_chat_is_the_updates_and_not_whatever_the_reply_says(self):
        assert check([send(chat_id=222)], chat_id=222)[1] == 0
        assert check([send(chat_id=222)], chat_id=111)[1] == 1

    def test_a_bool_is_not_an_id(self):
        """`True == 1` in Python: a chat or message named `true` must not pass for number 1."""
        assert check([send(chat_id=True)], chat_id=1) == ([], 1)
        assert check([edit(message_id=True)]) == ([], 1)


class TestTheSitesOrigin:
    @pytest.mark.parametrize(
        ("base", "origin"),
        [
            ("https://logistics.example.org", "https://logistics.example.org"),
            ("https://logistics.example.org:8443", "https://logistics.example.org:8443"),
            ("https://logistics.example.org/app", "https://logistics.example.org"),
            ("http://logistics.example.org", ""),
            ("http://localhost:5173", ""),
            ("", ""),
        ],
    )
    def test_it_is_derived_from_the_public_address_and_only_when_https(
        self, settings, base, origin
    ):
        settings.PUBLIC_BASE_URL = base
        assert replies.site_origin() == origin

    def test_a_link_to_another_port_is_another_site(self, settings):
        settings.PUBLIC_BASE_URL = "https://logistics.example.org:8443"
        origin = replies.site_origin()
        link = send(reply_markup=keyboard([button(url="https://logistics.example.org/x")]))
        assert check([link], origin=origin) == ([], 1)


class TestTheSitesOwnRepliesPass:
    """The check is a net for a bug, so a reply the site really makes must never fall into it: a
    dropped action would be a message that never arrives."""

    def test_every_kind_of_reply_the_bot_gives_passes_its_own_check(
        self, gateway, staff, member, link, make_item, make_loan, make_entry
    ):
        link(staff, 222, "osc_staff", access=TokenScope.READ_WRITE)
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        entry = make_entry(member, "Folding chair", 6, state="completed")

        def every_action_passes(actions):
            assert actions, "the reply was empty"
            press = next(
                (
                    a["params"]["callback_query_id"]
                    for a in actions
                    if a["method"] == "answerCallbackQuery"
                ),
                None,
            )
            safe, dropped = check(actions, chat_id=222, callback_id=press)
            assert dropped == 0 and safe == actions, actions

        for text in (
            "/help", "/me", "/dashboard", "/loans", "/loans all", f"/loan {loan.reference}",
            "/storage", f"/entry {entry.reference}", "/stored", "/find stool", "/request",
            "/cancel", "/link", "/nonsense", "some words",
        ):  # fmt: skip
            every_action_passes(gateway.say(text, uid=222, username="osc_staff"))
        for data in (
            f"v:l:{loan.pk}", f"a:l:{loan.pk}:approve", f"a:l:{loan.pk}:reject", "p:l:1:all",
            f"v:s:{entry.pk}", "w:f:loan", "w:f:storage", "no-such-button",
        ):  # fmt: skip
            every_action_passes(gateway.tap(data, uid=222, username="osc_staff"))

    def test_the_notification_buttons_pass_the_check_too(self):
        from apps.telegram import render

        loan = {"id": 5, "actions": {"approve": True, "reject": True, "cancel": True}}
        actions = [send(reply_markup={"inline_keyboard": render.loan_buttons(loan)})]
        assert check(actions) == (actions, 0)


class TestRunningThem:
    def test_the_actions_run_in_order_each_with_its_own_call(self, bot_api):
        actions = [answer(text="Done"), edit(text="<b>Now</b>", parse_mode="HTML"), send()]
        replies.run(actions, chat_id=CHAT, callback_id="cb1")
        assert bot_api.methods == ["answerCallbackQuery", "editMessageText", "sendMessage"]
        assert [params for _, params in bot_api.calls] == [a["params"] for a in actions]
        assert bot_api.rsps.calls[0].request.url == BOT_API + "answerCallbackQuery"

    def test_what_is_refused_is_never_sent_and_is_counted_in_a_warning(self, bot_api, caplog):
        actions = [
            send(text="fine"),
            send(chat_id=222, text="not for them"),
            {"method": "deleteMessage", "params": {"chat_id": CHAT, "message_id": 1}},
        ]
        with caplog.at_level(logging.DEBUG):
            replies.run(actions, chat_id=CHAT, callback_id=None)
        assert bot_api.texts == ["fine"]
        (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert "refused by the site's own check: 2" in warning.getMessage()
        assert "not for them" not in caplog.text

    def test_a_good_reply_logs_no_warning(self, bot_api, caplog):
        with caplog.at_level(logging.DEBUG):
            replies.run([send()], chat_id=CHAT, callback_id=None)
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_nothing_to_run_makes_no_call(self, bot_api):
        replies.run([], chat_id=CHAT, callback_id=None)
        replies.run(None, chat_id=CHAT, callback_id=None)
        assert bot_api.calls == []

    @pytest.mark.parametrize(
        ("code", "description"),
        [(403, "Forbidden: bot was blocked by the user"), (400, "Bad Request: chat not found")],
    )
    def test_a_refusal_by_telegram_does_not_stop_the_next_action(
        self, bot_api, caplog, code, description
    ):
        bot_api.refuse("sendMessage", code, description)
        actions = [send(text="private first words"), answer(), send(text="private last words")]
        with caplog.at_level(logging.DEBUG):
            replies.run(actions, chat_id=CHAT, callback_id="cb1")
        assert bot_api.methods == ["sendMessage", "answerCallbackQuery", "sendMessage"]
        lines = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
        assert lines == [f"Telegram reply failed: sendMessage was refused with code {code}"] * 2
        assert "private" not in caplog.text and description not in caplog.text

    def test_flood_control_is_logged_and_not_waited_for_or_retried(self, bot_api, caplog):
        bot_api.refuse("sendMessage", 429, "Too Many Requests: retry after 30", retry_after=30)
        with caplog.at_level(logging.DEBUG):
            replies.run([send(), edit()], chat_id=CHAT, callback_id=None)
        assert bot_api.methods == ["sendMessage", "editMessageText"]  # one try each, no sleeping
        assert "code 429" in caplog.text

    def test_a_connection_failure_does_not_stop_the_next_action_nor_leak_the_token(
        self, bot_api, caplog
    ):
        bot_api.answer("sendMessage", body=requests.ConnectionError(f"failed to reach {BOT_API}"))
        with caplog.at_level(logging.DEBUG):
            replies.run([send(text="first"), answer()], chat_id=CHAT, callback_id="cb1")
        assert bot_api.methods == ["sendMessage", "answerCallbackQuery"]
        assert "got no answer from Telegram" in caplog.text
        assert BOT_TOKEN not in caplog.text and "api.telegram.org" not in caplog.text

    def test_a_timeout_is_the_same_as_any_other_failure(self, bot_api, caplog):
        bot_api.answer("sendMessage", body=requests.Timeout("read timed out"))
        with caplog.at_level(logging.DEBUG):
            replies.run([send(), answer()], chat_id=CHAT, callback_id="cb1")
        assert bot_api.methods == ["sendMessage", "answerCallbackQuery"]

    def test_an_answer_that_is_not_the_bot_apis_is_survived(self, bot_api):
        bot_api.answer("sendMessage", status=502, body="<html>bad gateway</html>")
        replies.run([send(), answer()], chat_id=CHAT, callback_id="cb1")
        assert bot_api.methods == ["sendMessage", "answerCallbackQuery"]

    def test_a_bug_in_the_client_is_logged_by_its_class_and_the_rest_still_run(
        self, bot_api, caplog
    ):
        real = botapi.call
        calls = []

        def bug_once(method, params):
            calls.append(method)
            if len(calls) == 1:
                raise RuntimeError(f"boom PRIVATE-WORDS {BOT_TOKEN}")
            return real(method, params)

        with (
            caplog.at_level(logging.DEBUG),
            mock.patch("apps.telegram.replies.botapi.call", bug_once),
        ):
            replies.run([send(text="PRIVATE-WORDS"), answer()], chat_id=CHAT, callback_id="cb1")
        assert calls == ["sendMessage", "answerCallbackQuery"]
        assert "sendMessage raised RuntimeError" in caplog.text
        assert "PRIVATE" not in caplog.text and BOT_TOKEN not in caplog.text

    def test_nothing_that_escapes_holds_the_token(self, bot_api, settings):
        """`run` never raises, whatever the Bot API does; and what the client raises on its own
        (the two exceptions the callers catch) carries no address."""
        bot_api.answer("sendMessage", body=requests.ConnectionError(f"failed {BOT_API}sendMessage"))
        replies.run([send()], chat_id=CHAT, callback_id=None)  # does not raise
        with pytest.raises(botapi.TelegramUnreachable) as raised:
            botapi.call("sendMessage", {"chat_id": CHAT, "text": "x"})
        assert BOT_TOKEN not in str(raised.value) and BOT_TOKEN not in repr(raised.value)
        assert raised.value.__cause__ is None and raised.value.__suppress_context__

    def test_without_a_token_nothing_is_attempted_and_nothing_raises(
        self, bot_api, settings, caplog
    ):
        settings.TELEGRAM_BOT_TOKEN = ""
        with caplog.at_level(logging.DEBUG):
            replies.run([send(), send()], chat_id=CHAT, callback_id=None)
        assert bot_api.calls == []

    def test_a_notice_is_a_plain_message_to_that_chat(self, bot_api):
        replies.notice(CHAT, replies.OFF_TEXT)
        assert bot_api.calls == [("sendMessage", {"chat_id": CHAT, "text": replies.OFF_TEXT})]

    def test_a_notice_that_fails_does_not_raise(self, bot_api):
        bot_api.refuse("sendMessage", 403, "Forbidden")
        replies.notice(CHAT, replies.ERROR_TEXT)


class TestThroughTheWebhook:
    """A handler that went wrong cannot talk to anyone but the person who just wrote."""

    def hostile(self, actions):
        reply = Reply(CHAT)
        reply.actions = actions
        return reply

    def test_actions_for_another_chat_or_another_method_are_not_sent(
        self, webhook, bot_api, member, link, caplog
    ):
        link(member, CHAT)
        actions = [
            send(chat_id=999, text="to a stranger"),
            {"method": "deleteMessage", "params": {"chat_id": CHAT, "message_id": 5}},
            send(text="to the person", reply_markup=keyboard([button(url="https://evil.example")])),
            send(text="the one that is fine"),
        ]
        with (
            caplog.at_level(logging.DEBUG),
            mock.patch.object(dispatch, "handle", return_value=self.hostile(actions)),
        ):
            assert webhook.message("/help").status_code == 200
        assert bot_api.texts == ["the one that is fine"]
        assert "refused by the site's own check: 3" in caplog.text
        assert "stranger" not in caplog.text

    def test_the_chat_checked_is_the_updates_not_the_replys(self, webhook, bot_api, member, link):
        """A reply that was built for another chat is not sent there, even if its own `chat_id`
        agrees with its actions: the update is the authority."""
        link(member, CHAT)
        elsewhere = Reply(999)
        elsewhere.send("for 999")
        with mock.patch.object(dispatch, "handle", return_value=elsewhere):
            webhook.message("/help")
        assert bot_api.calls == []

    def test_an_answer_must_be_to_the_press_that_came_in(self, webhook, bot_api, member, link):
        link(member, CHAT)
        reply = Reply(CHAT, "cb-of-another-press", 7)
        reply.answer("not this press")
        reply.edit("this one is fine")
        with mock.patch.object(dispatch, "handle", return_value=reply):
            webhook.post(press_update(5100, "v:l:1"))
        assert bot_api.methods == ["editMessageText"]

    def test_too_many_actions_are_cut_to_the_limit(self, webhook, bot_api, member, link):
        link(member, CHAT)
        actions = [send(text=f"line {i}") for i in range(MAX_ACTIONS + 3)]
        with mock.patch.object(dispatch, "handle", return_value=self.hostile(actions)):
            webhook.post(message_update(5101, "/help"))
        assert bot_api.texts == [f"line {i}" for i in range(MAX_ACTIONS)]
