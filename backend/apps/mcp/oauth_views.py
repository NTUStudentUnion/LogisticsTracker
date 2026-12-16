"""The endpoints an assistant itself calls to sign in: discovery, registration, tokens, revocation.

Plain Django, like the MCP endpoint, and for the same reason: none of this is the REST API. They
take no cookie and no CSRF token (the callers are programs, and the credentials are in the request
body), and they answer in OAuth's own shapes (RFC 6749: `{"error", "error_description"}`), not
DRF's. All the rules are in `apps.accounts.oauth`; this file only reads the request and writes the
response.

- `/.well-known/oauth-protected-resource[/api/mcp]`: RFC 9728, this server's MCP endpoint and who
  signs people in;
- `/.well-known/oauth-authorization-server`: RFC 8414, where to register, where to send the person
  and where to get tokens;
- `POST /api/oauth/register`: RFC 7591, an assistant app registers itself (open, so it is rate
  limited and bounded);
- `POST /api/oauth/token`: the code (with PKCE) or a refresh token in, an access token and a new
  refresh token out;
- `POST /api/oauth/revoke`: RFC 7009, the assistant says it is done.

The person's screen (`/oauth/authorize`) is a page of the single-page app, answered by the
session-only API in `apps/accounts/oauth_api.py`. `MCP_ENABLED=false` switches all of this off with
the endpoint (a `404` for every method), and a request is never logged beyond the fact that it
failed."""

import json
import logging
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters

from apps.accounts import oauth

from . import ratelimit

logger = logging.getLogger(__name__)

# What each request body may be. These are a handful of short fields; anything bigger is not a
# client.
MAX_BODY_BYTES = 16 * 1024
MAX_LENGTH_DIGITS = 10  # a `Content-Length` with more significant digits is too big, unread
# How many assistant apps may register in a minute, all callers together: registration is open to
# anyone, so this is the brake on a flood (and the table's own cap is the other).
REGISTRATIONS_PER_MINUTE = 60


def _json(payload: Any, status: int = 200, **headers: str) -> HttpResponse:
    response = HttpResponse(
        json.dumps(payload, separators=(",", ":")),
        status=status,
        content_type="application/json; charset=utf-8",
    )
    response["Cache-Control"] = "no-store"
    for name, value in headers.items():
        response[name.replace("_", "-")] = value
    return response


def _error(error: str, description: str, status: int = 400, **headers: str) -> HttpResponse:
    return _json({"error": error, "error_description": description}, status, **headers)


def _off() -> HttpResponse | None:
    """The endpoints do not exist while the MCP endpoint is switched off."""
    if settings.MCP_ENABLED:
        return None
    return _json({"detail": "Not found."}, 404)


def _wrong_method(allowed: str) -> HttpResponse:
    return _error("invalid_request", f"Use {allowed}.", 405, Allow=allowed)


def _too_big(request: HttpRequest) -> HttpResponse | None:
    """A refusal for a body that is missing a length or too long, judged before anything is read."""
    declared = request.META.get("CONTENT_LENGTH", "")
    if not declared.isascii() or not declared.isdigit():
        return _error("invalid_request", "Send the request with a Content-Length header.", 411)
    # `int()` raises `ValueError` for a string of more than 4300 digits, which was a 500 for anyone
    # (these endpoints are open): a length of more digits than any allowed one has is too big
    # whatever its value, so it is never turned into a number. Leading zeros do not count.
    significant = declared.lstrip("0")
    if len(significant) > MAX_LENGTH_DIGITS or int(significant or "0") > MAX_BODY_BYTES:
        return _error("invalid_request", "The request is too large.", 413)
    return None


# --- Discovery ------------------------------------------------------------------------------------
def _document(request: HttpRequest, build) -> HttpResponse:
    if (refused := _off()) is not None:
        return refused
    if request.method not in ("GET", "HEAD"):
        return _wrong_method("GET")
    response = _json(build())
    # Public, and the same for everyone: a short cache spares the server a flood of discovery
    # requests without making a changed address take long to be noticed.
    response["Cache-Control"] = "public, max-age=300"
    return response


def protected_resource(request: HttpRequest) -> HttpResponse:
    return _document(request, oauth.protected_resource_metadata)


def authorization_server(request: HttpRequest) -> HttpResponse:
    return _document(request, oauth.authorization_server_metadata)


# --- Registration ---------------------------------------------------------------------------------
@csrf_exempt
def register(request: HttpRequest) -> HttpResponse:
    if (refused := _off()) is not None:
        return refused
    if request.method != "POST":
        return _wrong_method("POST")
    if (refused := _too_big(request)) is not None:
        return refused
    wait = ratelimit.charge_shared("oauth-register", REGISTRATIONS_PER_MINUTE)
    if wait is not None:
        return _error(
            "temporarily_unavailable",
            f"Too many registrations. Try again in {wait} seconds.",
            429,
            Retry_After=str(wait),
        )
    try:
        metadata = json.loads(request.body.decode("utf-8"))
    except (ValueError, RecursionError):
        return _error("invalid_client_metadata", "The request body is not valid JSON.")
    if not isinstance(metadata, dict):
        return _error("invalid_client_metadata", "The request body must be a JSON object.")
    try:
        client = oauth.register_client(metadata)
    except oauth.OAuthError as exc:
        return _error(exc.error, exc.description, exc.status)
    return _json(
        {
            "client_id": client.client_id,
            "client_name": client.name,
            "redirect_uris": client.redirect_uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "client_id_issued_at": int(client.created_at.timestamp()),
        },
        201,
    )


# --- Tokens ---------------------------------------------------------------------------------------
def _field(request: HttpRequest, name: str) -> str:
    value = request.POST.get(name, "")
    return value if isinstance(value, str) else ""


@csrf_exempt
@sensitive_post_parameters("code", "code_verifier", "refresh_token", "token")
def token(request: HttpRequest) -> HttpResponse:
    if (refused := _off()) is not None:
        return refused
    if request.method != "POST":
        return _wrong_method("POST")
    if (refused := _too_big(request)) is not None:
        return refused
    grant_type = _field(request, "grant_type")
    try:
        if grant_type == "authorization_code":
            grant = oauth.exchange_code(
                client_id=_field(request, "client_id"),
                code=_field(request, "code"),
                redirect_uri=_field(request, "redirect_uri"),
                code_verifier=_field(request, "code_verifier"),
            )
        elif grant_type == "refresh_token":
            grant = oauth.refresh(
                client_id=_field(request, "client_id"),
                refresh_token=_field(request, "refresh_token"),
            )
        else:
            return _error(
                "unsupported_grant_type",
                "Use grant_type=authorization_code or grant_type=refresh_token.",
            )
    except oauth.OAuthError as exc:
        return _error(exc.error, exc.description, exc.status)
    # RFC 6749 section 5.1: a token response is never cached.
    return _json(
        {
            "access_token": grant.access_token,
            "token_type": "Bearer",
            "expires_in": grant.expires_in,
            "refresh_token": grant.refresh_token,
            "scope": grant.scope,
        },
        Pragma="no-cache",
    )


@csrf_exempt
@sensitive_post_parameters("token")
def revoke(request: HttpRequest) -> HttpResponse:
    if (refused := _off()) is not None:
        return refused
    if request.method != "POST":
        return _wrong_method("POST")
    if (refused := _too_big(request)) is not None:
        return refused
    oauth.revoke_by_token(_field(request, "token"), _field(request, "client_id"))
    return _json({})
