"""Answering a person through the Bot API: what the webhook does with the actions a handler returns.

With the Serverless bot a relay ran the actions, and the relay checked each of them again before it
did (`telegram-bot/tgcloud/lib/relay.js`: `validateActions`), so that a site that was taken over, or
simply wrong, could still only talk to the person who had just written. With the webhook the site
runs them itself, so it keeps those rules: this file is that check, ported, and it is applied to
what the site's own code produced. A refusal here is therefore a bug in the site, not an attack, and
is logged as a warning with a count.

An action is checked as follows, and refused whole if any part fails:

* at most `MAX_ACTIONS` actions, whatever else they are;
* only `sendMessage`, `editMessageText` and `answerCallbackQuery`, with `params` holding only that
  method's keys (no `reply_to_message_id`, entities, `protect_content`, second chat, ...);
* `parse_mode` only `HTML`; `text` a string; `link_preview_options` only `is_disabled`, a boolean;
* `reply_markup` only an `inline_keyboard` of at most 20 rows of at most 8 buttons, each a button
  with exactly `text` and one of `callback_data` (at most 64 bytes) or `url`, and the `url` the
  site's own address (https only): no `web_app`, `login_url`, `switch_inline_query`, or link
  elsewhere;
* `sendMessage` and `editMessageText` must name **this update's chat** and no `inline_message_id`;
* `answerCallbackQuery` must answer **this update's button press**.

The actions that pass are run in order, each by itself: a refusal, a timeout or a bug in one is
logged (the method and Telegram's error code, never the text, the parameters, the exception's own
text or the token) and the next one still runs. Replies are **at most once**: the update is already
recorded as handled, so a reply that failed is not tried again. The token stays inside `botapi.py`.

This file is one of the three that may call the Bot API (the other two are the worker's outbox and
the operator's `telegram_webhook` command); a test in `apps/core/tests` holds that list.
"""

import logging
import re
from typing import Any

from django.conf import settings

from . import botapi
from .render import MAX_ACTIONS
from .updates import MAX_DATA

logger = logging.getLogger(__name__)

OFF_TEXT = "The Logistics Tracker bot is switched off at the moment."
ERROR_TEXT = "Sorry, something went wrong. Please try again in a moment."

# The only Bot API methods the site's replies may use. The first two act on a chat, the third on a
# button press. There is no deleteMessage: the site never needs it.
CHAT_METHODS = frozenset({"sendMessage", "editMessageText"})
METHODS = CHAT_METHODS | {"answerCallbackQuery"}

# ... and the only parameters of each.
_SEND_KEYS = frozenset({"chat_id", "text", "parse_mode", "reply_markup", "link_preview_options"})
PARAM_KEYS = {
    "sendMessage": _SEND_KEYS,
    "editMessageText": _SEND_KEYS | {"message_id"},
    "answerCallbackQuery": frozenset({"callback_query_id", "text", "show_alert"}),
}
MAX_BUTTON_ROWS = 20
MAX_BUTTONS_PER_ROW = 8

_ORIGIN = re.compile(r"https://[^/?#]+")
_MISSING = object()


def site_origin() -> str:
    """`https://host[:port]` of the site, the one place a link button may lead to; empty when the
    site's address is not https (Telegram opens only https addresses from a button anyway)."""
    match = _ORIGIN.match(settings.PUBLIC_BASE_URL)
    return match.group(0) if match else ""


def _is_id(value: object) -> bool:
    """A Telegram id: a whole number above zero (and not `True`, which `int` would let through)."""
    return type(value) is int and value > 0


def _valid_button(button: object, origin: str) -> bool:
    """A button is its text and exactly one of `callback_data` (a request back to the site) or `url`
    (a page of the site itself). A `web_app`, a `login_url`, a link to anywhere else is not one."""
    if not isinstance(button, dict) or not isinstance(button.get("text"), str) or len(button) != 2:
        return False
    data = button.get("callback_data")
    if isinstance(data, str):
        return len(data.encode()) <= MAX_DATA  # Telegram's limit is in bytes
    url = button.get("url")
    if isinstance(url, str):
        return origin != "" and (url == origin or url.startswith(origin + "/"))
    return False


def _valid_markup(markup: object, origin: str) -> bool:
    if markup is _MISSING:
        return True
    if not isinstance(markup, dict) or set(markup) != {"inline_keyboard"}:
        return False
    rows = markup["inline_keyboard"]
    return (
        isinstance(rows, list)
        and len(rows) <= MAX_BUTTON_ROWS
        and all(
            isinstance(row, list)
            and len(row) <= MAX_BUTTONS_PER_ROW
            and all(_valid_button(button, origin) for button in row)
            for row in rows
        )
    )


def _valid_params(method: str, params: dict[str, Any], origin: str) -> bool:
    """The parameters of one action: only the keys of its method, each of the right kind."""
    if any(key not in PARAM_KEYS[method] for key in params):
        return False
    if "text" in params and not isinstance(params["text"], str):
        return False
    if method == "answerCallbackQuery":
        return "show_alert" not in params or type(params["show_alert"]) is bool
    if "parse_mode" in params and params["parse_mode"] != "HTML":
        return False
    if method == "editMessageText" and not _is_id(params.get("message_id")):
        return False
    if not isinstance(params.get("text"), str):  # a message says something
        return False
    if "link_preview_options" in params:
        options = params["link_preview_options"]
        if not isinstance(options, dict) or any(key != "is_disabled" for key in options):
            return False
        if "is_disabled" in options and type(options["is_disabled"]) is not bool:
            return False
    return _valid_markup(params.get("reply_markup", _MISSING), origin)


def validate(
    actions: object, *, chat_id: int, callback_id: str | None, origin: str
) -> tuple[list[dict[str, Any]], int]:
    """The actions that may run, and how many were refused (`dropped`, counting any beyond the
    limit). `chat_id` and `callback_id` are those of the update being answered, taken from the
    update and not from the reply."""
    if not isinstance(actions, list):
        return [], 0
    safe: list[dict[str, Any]] = []
    for action in actions[:MAX_ACTIONS]:
        if not isinstance(action, dict):
            continue
        method = action.get("method")
        if not isinstance(method, str) or method not in METHODS:
            continue
        params = action.get("params")
        if not isinstance(params, dict) or not _valid_params(method, params, origin):
            continue
        if method == "answerCallbackQuery":
            if callback_id is None or params.get("callback_query_id") != callback_id:
                continue
        elif (
            not _is_id(params.get("chat_id"))
            or params["chat_id"] != chat_id
            or "inline_message_id" in params
        ):
            continue
        safe.append({"method": method, "params": params})
    return safe, len(actions) - len(safe)


def _call(method: str, params: dict[str, Any]) -> None:
    """One Bot API call whose failure is logged by its code and never raised."""
    try:
        botapi.call(method, params)
    except botapi.TelegramRefused as exc:
        logger.warning("Telegram reply failed: %s was refused with code %s", method, exc.code)
    except botapi.TelegramUnreachable:
        logger.warning("Telegram reply failed: %s got no answer from Telegram", method)
    except Exception as exc:  # a bug: the class only, its text is not ours to log
        logger.error("Telegram reply failed: %s raised %s", method, type(exc).__name__)


def run(actions: object, *, chat_id: int, callback_id: str | None) -> None:
    """Run the actions that pass the check, in order. Never raises."""
    safe, dropped = validate(
        actions, chat_id=chat_id, callback_id=callback_id, origin=site_origin()
    )
    if dropped:
        logger.warning(
            "Telegram reply actions refused by the site's own check: %s (a bug in the site)",
            dropped,
        )
    for action in safe:
        _call(action["method"], action["params"])


def notice(chat_id: int, text: str) -> None:
    """Say a line to a chat that is not an answer to anything the handler did (the bot is off, or
    it failed). Never raises."""
    _call("sendMessage", {"chat_id": chat_id, "text": text})
