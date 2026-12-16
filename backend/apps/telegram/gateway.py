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
"""

import hashlib
import hmac
import json
import logging
import pathlib
import traceback

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import dispatch, limits, updates
from .models import SeenUpdate
from .util import is_number

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
# A `Content-Length` of more digits than this is over the bound whatever it says, and is refused
# before `int()` sees it: Python raises `ValueError` for a string of thousands of digits, which
# was a 500 instead of a 413.
MAX_LENGTH_DIGITS = 10


def _json(body: dict, status: int = 200) -> JsonResponse:
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _secrets() -> list[bytes]:
    return [
        hashlib.sha256(secret.encode()).digest()
        for secret in (settings.TELEGRAM_GATEWAY_SECRET, settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS)
        if secret
    ]


def _authorised(request) -> bool | None:
    """True for a good secret, False for a bad one, None when none is configured."""
    known = _secrets()
    if not known:
        return None
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, presented = header.partition(" ")
    digest = hashlib.sha256(presented.strip().encode()).digest()
    # Every configured secret is compared, whatever the first answer, so timing says nothing.
    matches = [hmac.compare_digest(digest, secret) for secret in known]
    return scheme.lower() == "bearer" and any(matches)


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


def _read_body(request) -> bytes | JsonResponse:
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
            return _json({"error": "too_large"}, 413)
        return request.read(MAX_BODY_BYTES)
    if length == "" and _is_chunked(request):
        body = request.META["wsgi.input"].read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            return _json({"error": "too_large"}, 413)
        return body
    return _json({"error": "length_required"}, 411)


@csrf_exempt
@transaction.non_atomic_requests
def telegram_gateway(request):
    if not settings.TELEGRAM_ENABLED:
        return HttpResponse(status=404)
    if request.method != "POST":
        response = _json({"error": "method_not_allowed"}, 405)
        response["Allow"] = "POST"
        return response
    authorised = _authorised(request)
    if authorised is None:
        logger.error("The Telegram gateway has no secret configured (TELEGRAM_GATEWAY_SECRET).")
        return _json({"error": "not_configured"}, 503)
    if not authorised:
        return _json({"error": "unauthorized"}, 401)

    body = _read_body(request)
    if isinstance(body, HttpResponse):
        return body
    try:
        payload = json.loads(body.decode("utf-8"))
        incoming = updates.parse(payload)
    except (ValueError, RecursionError):  # bad JSON, bad UTF-8, or a body that is not an update
        return _json({"error": "bad_request"}, 400)
    if incoming is None:
        return _json({"actions": []})

    wait = limits.charge(f"update:{incoming.telegram_id}", settings.TELEGRAM_RATE_LIMIT_PER_MINUTE)
    if wait is not None:
        response = _json({"error": "rate_limited", "retry_after": wait}, 429)
        response["Retry-After"] = str(wait)
        return response

    try:
        with transaction.atomic():
            try:
                with transaction.atomic():
                    SeenUpdate.objects.create(update_id=incoming.update_id)
            except IntegrityError:
                return _json({"actions": []})  # already handled
            reply = dispatch.handle(incoming)
    except Exception as exc:  # a bug: nothing is shown, the update is not marked as seen
        # Where it failed, never what it said: an exception's text can hold what the person typed
        # (`invalid literal for int(): '...'`), and nothing a person wrote goes in the log.
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        logger.error(
            "Telegram gateway failed handling a %s update: %s at %s:%s",
            incoming.kind,
            type(exc).__name__,
            pathlib.PurePath(frame.filename).name,
            frame.lineno,
        )
        return _json({"error": "internal"}, 500)
    logger.info("Telegram update handled: kind=%s actions=%s", incoming.kind, len(reply.actions))
    return _json({"actions": reply.actions})
