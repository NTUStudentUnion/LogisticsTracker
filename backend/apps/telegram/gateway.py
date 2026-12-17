"""`POST /api/telegram/gateway`: where the Serverless bot hands over what people send it.

The bot (`telegram-bot/`, running on Telegram Serverless) is a relay: it forwards each private-chat
update and runs the small list of reply actions this answers with. All the rules are on this side.
Plain Django, not DRF, and not in the OpenAPI schema, like the MCP endpoint, and it checks in the
same order: cheapest and least informative first.

1. **Kill switch.** `TELEGRAM_ENABLED` false is a `404`, as if the route were not there.
2. **Method.** Only `POST`.
3. **The gateway secret.** `Authorization: Bearer <secret>`, compared in constant time with the
   current secret and the previous one (rotation). Nothing set is a `503` and an error logged: the
   gateway fails closed. A wrong or missing secret is one identical `401`.
4. **Body.** A `Content-Length` (`413` over 64 KB, before it is read), or else a body the server
   has de-chunked (`Transfer-Encoding: chunked`, read up to the bound plus one byte: `413` if more
   comes); neither is a `411`. A JSON object (`400`).
5. **The update** is parsed strictly (`updates.parse`): malformed is a `400`; anything that is not
   a private chat with a person is acknowledged and ignored.
6. **Rate limit** per Telegram account (`TELEGRAM_RATE_LIMIT_PER_MINUTE`, counted in PostgreSQL,
   shared by every instance), charged before any work and committed by itself: `429`.
7. **De-duplication.** Telegram's `update_id` is recorded in the same transaction as the handling,
   so a delivery that is repeated (a timeout, a retry) is answered with nothing instead of being
   done twice, and a failure rolls the record back so that a retry is handled.

What is logged is the kind of update and whether it worked: never the text, a name or the secret.

**Every non-2xx this view answers is a choice** (the relay reads them: `telegram-bot/`): 404 (off),
405 (not `POST`), 401 (secret), 503 (no secret set: a setting only an operator can fix), 411 and
413 (the body), 400 (not an update), 429 (too many) and 500 (a bug: the update is not recorded, so
a retry is handled).

**The second way in** (`webhook.py`) shares everything from the body onwards: the functions below
(`read_body`, `parse_update`, `handle_update`, `secret_matches`) are called by both views, so the
two endpoints cannot read an update, limit it, record it or handle it differently. They differ in
who is talking (a bearer secret from the relay, Telegram's own header) and in who answers the
person (the relay runs the actions this returns; the webhook sends them itself).
"""

import hashlib
import hmac
import json
import logging
import pathlib
import traceback
from dataclasses import dataclass
from typing import Literal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import dispatch, limits, updates
from .models import SeenUpdate
from .render import Reply
from .util import is_number

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
# A `Content-Length` of more digits than this is over the bound whatever it says, and is refused
# before `int()` sees it: Python raises `ValueError` for a string of thousands of digits, which
# was a 500 instead of a 413.
MAX_LENGTH_DIGITS = 10

# The keys of a Telegram update that this bot takes (`updates.parse` reads these three).
UPDATE_KEYS = ("message", "callback_query", "my_chat_member")


def json_response(body: dict, status: int = 200) -> JsonResponse:
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    return response


def secret_digests(*secrets: str) -> list[bytes]:
    """The SHA-256 digests of the secrets that are set (a blank one is not a secret)."""
    return [hashlib.sha256(secret.encode()).digest() for secret in secrets if secret]


def secret_matches(presented: str, known: list[bytes]) -> bool:
    """Whether `presented` is one of the secrets whose digests are `known`, in constant time.

    Both sides are hashed first, so the comparison is between two strings of the same length that
    say nothing about the secret's, and every configured secret is compared whatever the first
    answer was, so the time says nothing about which one matched.
    """
    digest = hashlib.sha256(presented.strip().encode()).digest()
    matches = [hmac.compare_digest(digest, secret) for secret in known]
    return any(matches)


def _secrets() -> list[bytes]:
    return secret_digests(
        settings.TELEGRAM_GATEWAY_SECRET, settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS
    )


def _authorised(request) -> bool | None:
    """True for a good secret, False for a bad one, None when none is configured."""
    known = _secrets()
    if not known:
        return None
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, presented = header.partition(" ")
    matched = secret_matches(presented, known)
    return scheme.lower() == "bearer" and matched


def _is_chunked(request) -> bool:
    """Whether the body arrives chunked and the server hands it over already de-chunked.

    Both have to hold. `Transfer-Encoding` must end in `chunked` (a request has no `Content-Length`
    then), and the WSGI server must say that its input stream ends where the body does
    (`wsgi.input_terminated`: gunicorn sets it, Django's `runserver` does not). Without the second,
    a read would take the chunk framing for the body or wait for bytes that never come.
    """
    codings = request.META.get("HTTP_TRANSFER_ENCODING", "").split(",")
    return codings[-1].strip().lower() == "chunked" and bool(
        request.META.get("wsgi.input_terminated")
    )


def read_body(request) -> bytes | JsonResponse:
    """The body, at most `MAX_BODY_BYTES` of it, or the response that refuses it.

    A `Content-Length` decides when there is one, chunked or not. Without one, the body is read from
    the server's own input stream, and only when the request is chunked: Django's request stops at
    `CONTENT_LENGTH`, so with none it would give an empty body, and reading the stream of a request
    that says neither how long it is nor that it is chunked could wait for ever. The chunked read
    asks for one byte more than the bound, to tell a longer body from one of exactly that size.
    """
    length = request.META.get("CONTENT_LENGTH", "")
    if is_number(length):
        if len(length) > MAX_LENGTH_DIGITS or int(length) > MAX_BODY_BYTES:
            return json_response({"error": "too_large"}, 413)
        return request.read(MAX_BODY_BYTES)
    if length == "" and _is_chunked(request):
        body = request.META["wsgi.input"].read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            return json_response({"error": "too_large"}, 413)
        return body
    return json_response({"error": "length_required"}, 411)


@dataclass(frozen=True)
class Outcome:
    """What became of an update at one step of the pipeline, for the view to answer in its own way.

    `kind` is one of: from `parse_update`, `malformed` (not an update this bot understands: `label`
    says which kind it claimed to be and why it was refused, never what it held), `ignored` (not
    for a private chat with a person, or a kind the bot does not take) and `parsed` (`incoming` is
    set); from `handle_update`, `rate_limited` (`retry_after` seconds), `duplicate` (already
    handled), `failed` (a bug: logged, not recorded as seen) and `handled` (`reply` is set).
    """

    kind: Literal[
        "malformed", "ignored", "parsed", "rate_limited", "duplicate", "failed", "handled"
    ]
    incoming: updates.Incoming | None = None
    reply: Reply | None = None
    retry_after: int = 0
    label: str = ""


def _claimed_kind(payload: object) -> str:
    """Which kind of update a refused body claimed to be: a fixed word, never anything it held."""
    if not isinstance(payload, dict):
        return "unreadable"
    for key in UPDATE_KEYS:
        if key in payload:
            return key
    return "other"


def parse_update(body: bytes) -> Outcome:
    """The body as an update: `parsed` with the `Incoming`, `ignored`, or `malformed`."""
    payload: object = None
    try:
        payload = json.loads(body.decode("utf-8"))
        incoming = updates.parse(payload)
    except (ValueError, RecursionError) as exc:  # bad JSON, bad UTF-8, or not an update
        return Outcome("malformed", label=f"{_claimed_kind(payload)}, {type(exc).__name__}")
    if incoming is None:
        return Outcome("ignored")
    return Outcome("parsed", incoming=incoming)


def handle_update(incoming: updates.Incoming, source: str) -> Outcome:
    """Limit, record and handle one update. `source` (`gateway` or `webhook`) only words the log.

    The count of the rate limit is committed by itself, before any work. The update's id and the
    handling are one transaction, so a repeat does nothing and a failure leaves the id unrecorded:
    a retry is handled. The transaction is over when this returns: whatever the caller does with
    `reply` (the webhook's Bot API calls) happens after the commit, never inside it.
    """
    wait = limits.charge(f"update:{incoming.telegram_id}", settings.TELEGRAM_RATE_LIMIT_PER_MINUTE)
    if wait is not None:
        return Outcome("rate_limited", retry_after=wait)

    try:
        with transaction.atomic():
            try:
                with transaction.atomic():
                    SeenUpdate.objects.create(update_id=incoming.update_id)
            except IntegrityError:
                return Outcome("duplicate")  # already handled
            reply = dispatch.handle(incoming)
    except Exception as exc:  # a bug: nothing is shown, the update is not marked as seen
        # Where it failed, never what it said: an exception's text can hold what the person typed
        # (`invalid literal for int(): '...'`), and nothing a person wrote goes in the log.
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        logger.error(
            "Telegram %s failed handling a %s update: %s at %s:%s",
            source,
            incoming.kind,
            type(exc).__name__,
            pathlib.PurePath(frame.filename).name,
            frame.lineno,
        )
        return Outcome("failed")
    return Outcome("handled", reply=reply)


@csrf_exempt
@transaction.non_atomic_requests
def telegram_gateway(request):
    if not settings.TELEGRAM_ENABLED:
        return HttpResponse(status=404)
    if request.method != "POST":
        response = json_response({"error": "method_not_allowed"}, 405)
        response["Allow"] = "POST"
        return response
    authorised = _authorised(request)
    if authorised is None:
        logger.error("The Telegram gateway has no secret configured (TELEGRAM_GATEWAY_SECRET).")
        return json_response({"error": "not_configured"}, 503)
    if not authorised:
        return json_response({"error": "unauthorized"}, 401)

    body = read_body(request)
    if isinstance(body, HttpResponse):
        return body
    parsed = parse_update(body)
    if parsed.kind == "malformed":
        return json_response({"error": "bad_request"}, 400)
    if parsed.incoming is None:  # ignored
        return json_response({"actions": []})
    incoming = parsed.incoming

    outcome = handle_update(incoming, "gateway")
    if outcome.kind == "rate_limited":
        response = json_response({"error": "rate_limited", "retry_after": outcome.retry_after}, 429)
        response["Retry-After"] = str(outcome.retry_after)
        return response
    if outcome.kind == "duplicate":
        return json_response({"actions": []})
    if outcome.reply is None:  # failed
        return json_response({"error": "internal"}, 500)
    logger.info(
        "Telegram update handled: kind=%s actions=%s", incoming.kind, len(outcome.reply.actions)
    )
    return json_response({"actions": outcome.reply.actions})
