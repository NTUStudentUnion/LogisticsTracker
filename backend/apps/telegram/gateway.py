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
4. **Body.** A `Content-Length` is required (`411`), at most 64 KB (`413`, before it is read), a
   JSON object (`400`).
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

    length = request.META.get("CONTENT_LENGTH", "")
    if not is_number(length):
        return _json({"error": "length_required"}, 411)
    if int(length) > MAX_BODY_BYTES:
        return _json({"error": "too_large"}, 413)
    try:
        payload = json.loads(request.read(MAX_BODY_BYTES + 1)[:MAX_BODY_BYTES].decode("utf-8"))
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
