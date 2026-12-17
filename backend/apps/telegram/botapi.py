"""A very small client for the Telegram Bot API: `call` for any method, and `send_message` for the
notifications.

Who calls it, and why each of the three may (`apps/core/tests/test_deploy_contract.py` holds this
list, and that nothing else calls it or reads the token):

* `outbox.py`, **the worker**: `sendMessage`, the Telegram copy of every notification.
* `replies.py`, **the web service, in webhook mode only**: the replies to what people write to the
  bot (`sendMessage`, `editMessageText`, `answerCallbackQuery`, each checked first). With the
  Serverless bot a relay sent those with the platform's own credentials and the web service never
  held the token; in webhook mode the web service holds it too, which is what that mode costs.
* `management/commands/telegram_webhook.py`, **the operator**: `setWebhook`, `getWebhookInfo` and
  `deleteWebhook`, run from the operator's own machine or a one-off container, never as a Cloud
  Run job.

**The token is in the URL, so the URL must never leave this module.** `requests` puts the address
into the text of most of its exceptions, and a logged exception is how a token reaches a log. Every
failure is therefore re-raised as one of the two exceptions below, which carry a description and
never the address, and `logfilters.RedactBotTokens` is a second net for anything that slips through.
(The parameters of a call never leave it either: `setWebhook` carries the webhook secret.)
"""

import logging
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org/bot{token}/{method}"
TIMEOUT_SECONDS = 10


class TelegramRefused(Exception):
    """Telegram answered and said no. `code` is the Bot API's `error_code`; a 403 or a 400 about the
    chat is final, a 429 carries `retry_after`, and 5xx are Telegram's own trouble."""

    def __init__(self, code: int, description: str, retry_after: int | None = None) -> None:
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description
        self.retry_after = retry_after


class TelegramUnreachable(Exception):
    """The call did not get an answer (no token, a timeout, a connection failure, an answer that
    was not the Bot API's). Safe to try again later."""


def configured() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN)


def call(method: str, params: dict[str, Any]) -> Any:
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        raise TelegramUnreachable("TELEGRAM_BOT_TOKEN is not set")
    try:
        response = requests.post(
            API_URL.format(token=token, method=method), json=params, timeout=TIMEOUT_SECONDS
        )
    except requests.RequestException as exc:  # its text can hold the address, which holds the token
        raise TelegramUnreachable(type(exc).__name__) from None
    try:
        body = response.json()
    except ValueError:
        raise TelegramUnreachable(f"HTTP {response.status_code}, not JSON") from None
    if not isinstance(body, dict):
        raise TelegramUnreachable(f"HTTP {response.status_code}, unexpected answer")
    if body.get("ok") is True:
        return body.get("result")
    parameters = body.get("parameters") if isinstance(body.get("parameters"), dict) else {}
    retry_after = parameters.get("retry_after")
    raise TelegramRefused(
        int(body.get("error_code") or response.status_code),
        str(body.get("description") or "")[:300],
        retry_after if isinstance(retry_after, int) else None,
    )


def send_message(
    chat_id: int,
    text: str,
    buttons: list[list[dict[str, str]]] | None = None,
    *,
    silent: bool = False,
) -> dict[str, Any]:
    """`silent` sends it without the sound or the buzz: it still arrives and can be read later."""
    params: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    if silent:
        params["disable_notification"] = True
    return call("sendMessage", params)
