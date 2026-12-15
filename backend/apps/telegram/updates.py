"""Reading what the Serverless bot sends: a minimised Telegram update.

The bot forwards only what the site needs (ids, a username, the text or the button data), and the
site does not trust even that to be well formed: anything else is refused as a bad request, and
updates that are not for a private chat with a person are dropped silently.
"""

from dataclasses import dataclass
from typing import Any, Literal

# What a person can send in one message or button: Telegram's own limits, enforced again here.
MAX_TEXT = 4096
MAX_DATA = 64
MAX_USERNAME = 32


class BadUpdate(ValueError):
    """The body is not an update this gateway understands."""


@dataclass(frozen=True)
class Incoming:
    kind: Literal["message", "callback", "member"]
    update_id: int
    telegram_id: int
    username: str
    chat_id: int
    text: str = ""  # the message text, or the button's data
    message_id: int | None = None
    callback_id: str | None = None
    member_status: str = ""


def _int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadUpdate(f"{what} must be a whole number")
    return value


def _obj(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BadUpdate(f"{what} must be an object")
    return value


def _str(value: Any, what: str, limit: int, *, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value):
        raise BadUpdate(f"{what} must be text")
    if len(value) > limit:
        raise BadUpdate(f"{what} is too long")
    return value


def parse(payload: Any) -> Incoming | None:
    """The update as an `Incoming`, None when it is to be ignored, `BadUpdate` when malformed."""
    update = _obj(payload, "the update")
    update_id = _int(update.get("update_id"), "update_id")
    if update_id < 0:
        raise BadUpdate("update_id must not be negative")

    if "message" in update:
        kind, body = "message", _obj(update["message"], "message")
    elif "callback_query" in update:
        kind, body = "callback", _obj(update["callback_query"], "callback_query")
    elif "my_chat_member" in update:
        kind, body = "member", _obj(update["my_chat_member"], "my_chat_member")
    else:
        return None

    sender = _obj(body.get("from"), "from")
    if sender.get("is_bot") is True:
        return None
    telegram_id = _int(sender.get("id"), "from.id")
    username = _str(sender.get("username"), "username", MAX_USERNAME)

    if kind == "callback":
        message = _obj(body.get("message"), "callback_query.message")
        chat = _obj(message.get("chat"), "chat")
    else:
        message = body
        chat = _obj(body.get("chat"), "chat")
    if chat.get("type") != "private":
        return None  # groups, channels: the bot does not work there
    chat_id = _int(chat.get("id"), "chat.id")
    if chat_id != telegram_id:  # in a private chat they are the same person
        return None

    if kind == "message":
        if not isinstance(body.get("text"), str):
            return None  # photos, stickers and the like: nothing to answer
        return Incoming(
            "message",
            update_id,
            telegram_id,
            username,
            chat_id,
            text=_str(body["text"], "text", MAX_TEXT),
            message_id=_int(body.get("message_id"), "message_id"),
        )
    if kind == "callback":
        callback_id = _str(body.get("id"), "callback id", 128, required=True)
        return Incoming(
            "callback",
            update_id,
            telegram_id,
            username,
            chat_id,
            text=_str(body.get("data"), "data", MAX_DATA, required=True),
            message_id=_int(message.get("message_id"), "message_id"),
            callback_id=callback_id,
        )
    new_member = _obj(body.get("new_chat_member"), "new_chat_member")
    return Incoming(
        "member",
        update_id,
        telegram_id,
        username,
        chat_id,
        member_status=_str(new_member.get("status"), "status", 20, required=True),
    )
