"""`POST /api/telegram/webhook`: Telegram posts what people send the bot straight to the site.

The second way to host the bot (the first is Telegram Serverless and `gateway.py`). There is no
relay and no third party: Telegram calls this address itself, the site handles the update exactly
as the gateway would (the same functions, `gateway.parse_update` and `gateway.handle_update`: who
the person is, what they may do, the confirmations, the rate limit, the de-duplication), and **the
site sends the replies** through the Bot API (`replies.py`). The price is that the web service
holds the bot token in this mode, which the gateway design avoided (there only the worker held it).
It is opt-in: `manage.py telegram_webhook set` points Telegram here, and nothing changes until it
is run. A bot has one webhook at a time, so this replaces the one Telegram Serverless manages.

In order, cheapest and least informative first:

1. **Method.** Only `POST`: a `405`.
2. **The secret.** Telegram sends the `secret_token` it was given by `setWebhook` in the header
   `X-Telegram-Bot-Api-Secret-Token`. It is compared in constant time with
   `TELEGRAM_WEBHOOK_SECRET` and `TELEGRAM_WEBHOOK_SECRET_PREVIOUS` (rotation), the way the gateway
   compares its own: wrong or missing is one identical `401`; none configured is a `503` and an
   error in the log (fails closed).
3. **The bot token.** Without `TELEGRAM_BOT_TOKEN` nothing could be answered, so it is a `503` and
   an error in the log *before anything is consumed*: Telegram retries, and no update is recorded
   as seen without having been answered.
4. **The body**, bounded as the gateway's is (`411`, `413`; a chunked body is read). A body that is
   not an update is a `200` with a warning, never an error (below).
5. **The kill switch.** `TELEGRAM_ENABLED` false: the bot is off. A person who wrote (or pressed a
   button) is told so, at most once a minute per chat, and nothing else happens: no record, no
   limit counted for the update, no handling.
6. **The rest, shared with the gateway:** the rate limit (silent `200`), the de-duplication (silent
   `200`), the handling. A bug in the handler is logged, the person is told once a minute that
   something went wrong, and the answer is still `200`. Only after the transaction has committed
   are the reply actions run.

**Every non-2xx this view answers is a choice**: `405` (not `POST`), `401` (secret), `503` (no
secret or no token set: setup problems that retrying may well cure, and nothing has been consumed),
`411` and `413` (a body without a length, or over the bound: Telegram's updates are a few
kilobytes, so this is never Telegram). Everything else is a `200` on purpose: **a non-2xx makes
Telegram send the same update again, and an update that always fails can hold up every update
behind it** (Telegram delivers them in order). So a malformed update, a rate limit, a repeat and a
bug in the handler are all answered `200`, and the log, not the status, says what happened.

What is logged is the kind of update and a class name or a code: never the text, a name, the token
or the secret.
"""

import logging

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt

from . import botapi, limits, replies
from .gateway import (
    UPDATE_KEYS,
    handle_update,
    json_response,
    parse_update,
    read_body,
    secret_digests,
    secret_matches,
)

logger = logging.getLogger(__name__)

PATH = "/api/telegram/webhook"
# The update types Telegram is asked to send (`allowed_updates` of `setWebhook`): the three the bot
# handles, which are the handlers of `telegram-bot/tgcloud/handlers/` and the keys `updates.parse`
# reads (`gateway.UPDATE_KEYS`; a test holds them equal). Telegram sends nothing else.
ALLOWED_UPDATES = UPDATE_KEYS
# Telegram's header for the secret token.
HEADER_META_KEY = "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"
# The most often a person is told, per chat, that the bot is off or that something went wrong.
NOTICE_LIMIT = 1


def current_secret() -> str:
    """The secret `setWebhook` is given: the current one. (The previous one is only still accepted.)

    The management command reads it here, so that this module is the only reader of the setting.
    """
    return settings.TELEGRAM_WEBHOOK_SECRET


def _secrets() -> list[bytes]:
    return secret_digests(
        settings.TELEGRAM_WEBHOOK_SECRET, settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS
    )


def _authorised(request) -> bool | None:
    """True for a good secret, False for a bad one, None when none is configured."""
    known = _secrets()
    if not known:
        return None
    return secret_matches(request.META.get(HEADER_META_KEY, ""), known)


def _tell(kind: str, chat_id: int, text: str) -> None:
    """Say `text` to the chat, but at most once a minute per chat and `kind` of notice.

    The notice has its own counter (never the update's own bucket, which would use up the person's
    allowance of real requests), and a failure to send it is logged by `replies`, not raised.
    """
    if limits.charge(f"{kind}:{chat_id}", NOTICE_LIMIT) is None:
        replies.notice(chat_id, text)


@csrf_exempt
@transaction.non_atomic_requests
def telegram_webhook(request):
    if request.method != "POST":
        response = json_response({"error": "method_not_allowed"}, 405)
        response["Allow"] = "POST"
        return response
    authorised = _authorised(request)
    if authorised is None:
        logger.error("The Telegram webhook has no secret configured (TELEGRAM_WEBHOOK_SECRET).")
        return json_response({"error": "not_configured"}, 503)
    if not authorised:
        return json_response({"error": "unauthorized"}, 401)
    if not botapi.configured():
        logger.error("The Telegram webhook has no bot token to answer with (TELEGRAM_BOT_TOKEN).")
        return json_response({"error": "not_configured"}, 503)

    body = read_body(request)
    if isinstance(body, HttpResponse):
        return body
    parsed = parse_update(body)
    if parsed.kind == "malformed":
        logger.warning("Telegram webhook refused a malformed update: %s", parsed.label)
        return json_response({})
    incoming = parsed.incoming
    if incoming is None:  # ignored: not a private chat with a person, or a kind of no interest
        return json_response({})

    if not settings.TELEGRAM_ENABLED:
        # Switched off: everything stays dark except one polite line to a person who is waiting
        # for an answer. A block or an unblock (`member`) is not answered.
        if incoming.kind != "member":
            _tell("off", incoming.chat_id, replies.OFF_TEXT)
        return json_response({})

    outcome = handle_update(incoming, "webhook")
    if outcome.kind == "failed":
        # Already logged by the class and where, never the text. A button press or a block gets no
        # extra message: the person pressing it can press again.
        if incoming.kind == "message":
            _tell("error", incoming.chat_id, replies.ERROR_TEXT)
        return json_response({})
    if outcome.reply is None:  # rate limited, or already handled: nothing to say
        return json_response({})

    # The transaction that recorded the update and did the work has committed (`handle_update`
    # returned): the person is answered only now, so that a reply is never sent for work that was
    # rolled back, and a slow Bot API holds no database transaction open.
    replies.run(outcome.reply.actions, chat_id=incoming.chat_id, callback_id=incoming.callback_id)
    logger.info(
        "Telegram webhook update handled: kind=%s actions=%s",
        incoming.kind,
        len(outcome.reply.actions),
    )
    return json_response({})
