"""The HTTP side of the MCP endpoint: `POST /api/mcp`.

A plain Django view, not DRF: it speaks JSON-RPC, authenticates with a bearer access key only (never
the session cookie, so it is CSRF-exempt by design and cannot be driven by a browser's ambient
credentials), and answers its own errors in the JSON-RPC shape. Everything about the protocol is in
`protocol.py` and everything about tools is in `server.py`; this file only decides whether a request
may be served at all, in this order, cheapest and least informative first:

1. kill switch (`MCP_ENABLED`): 404, as if the endpoint did not exist;
2. `Origin` (`origin.py`): 403 for a browser page from somewhere else;
3. method: anything but POST is 405 with `Allow: POST` (there is no server-to-client stream, so no
   GET, and no session, so no DELETE);
4. credentials: 401 with a `WWW-Authenticate` challenge;
5. rate limit (`ratelimit.py`, counted per person, the key's owner): 429 with `Retry-After`;
6. body size: 411 / 413 / 400 before the body is read;

and then hands the parsed body to the protocol. The request body, the `Authorization` header and the
key itself are never logged.

**Transactions.** The view is exempt from `ATOMIC_REQUESTS` (`non_atomic_requests`) and opens its
own transaction around the protocol call only (`protocol.handle`: every tool runs there). Everything
before it, the key lookup and above all the rate-limit charge, runs in autocommit. That is what lets
the charge be committed by itself, at once: a charge made inside the request's transaction would
hold the person's counter row until the end of a slow tool call (queueing their parallel calls
behind it) and would be rolled back with a failing request, so a loop of failing calls would never
be limited. What the tools do is unchanged: it commits together at the end of `handle`, and an
error that escapes it rolls it all back.
"""

import json
import logging
from typing import Any

from django.conf import settings
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_variables

from apps.accounts import oauth, services, tokens
from apps.accounts.models import AccessToken
from apps.core import dbpool

from . import origin, protocol, ratelimit
from .server import McpServer

logger = logging.getLogger(__name__)

# The most a request body may be. Nothing in front of Django refuses a larger one, so this is the
# check, and it is made before the body is read.
MAX_BODY_BYTES = 1024 * 1024
MAX_LENGTH_DIGITS = 10  # a `Content-Length` with more significant digits is too big, unread


def challenge(*, invalid_token: bool) -> str:
    """The `WWW-Authenticate` value of a 401 (RFC 6750). It carries `resource_metadata` (RFC 9728),
    the address of the document that tells an assistant how to sign in: that is what lets Claude and
    other connectors start the OAuth sign-in by themselves instead of asking for a key. A client
    that is configured with a key ignores it."""
    url = oauth.protected_resource_metadata_url()
    value = f'Bearer realm="logistics-tracker", resource_metadata="{url}"'
    return f'{value}, error="invalid_token"' if invalid_token else value


def _encode(payload: Any) -> bytes:
    """Compact JSON as UTF-8. Text is written as it is, not as \\u escapes, which keeps it short
    and readable; but a client can send a lone surrogate (`"\\ud800"` is valid JSON), which UTF-8
    cannot hold and which we may echo back (an id, a method name), so that one falls back to
    escapes rather than failing the request."""
    try:
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _body(status: int, payload: Any = None, **headers: str) -> HttpResponse:
    """A response with a compact UTF-8 JSON body (or none, for a 202), never cached.

    Extra headers are given by keyword with `_` for `-` (`Retry_After="5"`)."""
    if payload is None:
        response = HttpResponse(status=status)
        del response["Content-Type"]
    else:
        response = HttpResponse(
            _encode(payload), status=status, content_type="application/json; charset=utf-8"
        )
    response["Cache-Control"] = "no-store"
    for name, value in headers.items():
        response[name.replace("_", "-")] = value
    return response


def _refuse(status: int, slug: str, message: str, **headers: str) -> HttpResponse:
    """An HTTP-level refusal, in the JSON-RPC error shape (there is no request id to echo yet)."""
    exc = protocol.ProtocolError(protocol.INVALID_REQUEST, message, {"code": slug})
    return _body(status, protocol.error_body(None, exc), **headers)


def _rate_limited(wait: int) -> HttpResponse:
    return _refuse(
        429,
        "rate_limited",
        f"Too many requests. Try again in {wait} seconds.",
        Retry_After=str(wait),
    )


@sensitive_variables()
def _authenticate(request: HttpRequest) -> tuple[AccessToken | None, bool]:
    """The access key for this request, and whether the request offered a bearer credential at all.

    Only the `Authorization: Bearer` header counts. The session cookie is deliberately ignored, and
    so is any `?token=` in the URL (a credential in a URL ends up in logs and referrers)."""
    raw = tokens.parse_bearer_header(request.headers.get("Authorization"))
    if raw is None:
        return None, False
    found = services.authenticate_bearer(raw)
    return (found[0] if found else None), True


def _report_error(exc: BaseException, method: str | None) -> None:
    # The method name is the client's text, so it is cut; the body and arguments are never logged.
    logger.error(
        "MCP request failed (method=%s)",
        (method or "")[:60],
        exc_info=(type(exc), exc, exc.__traceback__),
    )


def _read_body(request: HttpRequest) -> bytes | HttpResponse:
    """The request body, or the response that refuses it. The size is judged from `Content-Length`
    before reading and enforced again on the read, so a lying client cannot get past the bound."""
    declared = request.META.get("CONTENT_LENGTH", "")
    if declared == "":
        # Django's WSGI request reads nothing without a length (a chunked upload would look empty),
        # so say so plainly rather than report "invalid JSON".
        return _refuse(411, "length_required", "Send the request with a Content-Length header.")
    if not declared.isascii() or not declared.isdigit():
        return _refuse(400, "bad_content_length", "The Content-Length header is not valid.")
    # `int()` raises `ValueError` for a string of more than 4300 digits, which was a 500. A length
    # of more digits than any allowed one has is over the bound whatever its value, so it is never
    # turned into a number. Leading zeros do not count.
    significant = declared.lstrip("0")
    if len(significant) > MAX_LENGTH_DIGITS or int(significant or "0") > MAX_BODY_BYTES:
        return _refuse(413, "body_too_large", "The request body is larger than 1 MB.")
    body = request.read(MAX_BODY_BYTES + 1)
    if len(body) > MAX_BODY_BYTES:
        return _refuse(413, "body_too_large", "The request body is larger than 1 MB.")
    return body


def _serve(request: HttpRequest) -> HttpResponse:
    if not settings.MCP_ENABLED:
        return _body(404, {"detail": "Not found."})

    if not origin.is_allowed(request.headers.get("Origin")):
        return _refuse(403, "origin_not_allowed", "Requests from this origin are not allowed.")

    if request.method != "POST":
        return _refuse(405, "method_not_allowed", "Send MCP messages with POST.", Allow="POST")

    token, offered = _authenticate(request)
    if token is None:
        # One answer for a missing, malformed, unknown, revoked or expired key, and for a key
        # whose owner has been deactivated: nobody can tell which it was.
        return _refuse(
            401,
            "unauthorized",
            "Sign the assistant in, or send an access key as 'Authorization: Bearer <key>'.",
            WWW_Authenticate=challenge(invalid_token=offered),
        )

    # Per person, not per key: a person may hold several keys and they share one allowance.
    wait = ratelimit.charge(token.user_id)
    if wait is not None:
        return _rate_limited(wait)

    body = _read_body(request)
    if isinstance(body, HttpResponse):
        return body
    try:
        payload = protocol.parse(body)
    except protocol.ProtocolError as exc:
        return _body(exc.http_status or 400, protocol.error_body(None, exc))

    if isinstance(payload, list) and len(payload) > 1:
        # A batch is that many requests; the first was charged on arrival. The charge is capped, so
        # an oversized batch (refused below anyway) cannot lock a person out for a whole minute.
        wait = ratelimit.charge(token.user_id, min(len(payload), protocol.MAX_BATCH) - 1)
        if wait is not None:
            return _rate_limited(wait)

    transport = protocol.Transport(
        protocol_version=request.headers.get("MCP-Protocol-Version"),
        method=request.headers.get("Mcp-Method"),
        name=request.headers.get("Mcp-Name"),
    )
    # The request's one transaction: the tools' work and nothing else (see the top of the file).
    with transaction.atomic():
        reply = protocol.handle(payload, McpServer(token), transport, report_error=_report_error)
    return _body(reply.status, reply.body)


@csrf_exempt
@transaction.non_atomic_requests
def mcp_endpoint(request: HttpRequest) -> HttpResponse:
    try:
        return _serve(request)
    except Exception as exc:
        if dbpool.is_pool_timeout(exc):
            # No database connection was free in time (only with a pool, DB_POOL_MAX_SIZE): the
            # assistant should wait and ask again, which is not an internal error.
            logger.warning("MCP request refused: no database connection was free in time")
            return _refuse(
                503,
                dbpool.BUSY_CODE,
                dbpool.BUSY_MESSAGE,
                Retry_After=str(dbpool.RETRY_AFTER_SECONDS),
            )
        # Nothing may escape as Django's HTML error page, which can carry a traceback in DEBUG. The
        # request must not commit half of whatever it was doing: an exception that left the
        # transaction in `_serve` has already rolled it back.
        logger.exception("MCP endpoint failed")
        exc = protocol.ProtocolError(protocol.INTERNAL_ERROR, "Internal error.")
        return _body(500, protocol.error_body(None, exc))
