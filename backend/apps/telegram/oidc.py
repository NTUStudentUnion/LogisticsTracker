"""Linking with "Log in with Telegram" (OpenID Connect, https://core.telegram.org/bots/telegram-login).

This proves a Telegram account by Telegram's own sign-in, in the person's own browser, so nothing
has to be typed or relayed: the authorisation-code flow with PKCE, run on the server.

1. `start` (signed in, not yet linked) makes a state, a nonce and a PKCE verifier, keeps them in the
   person's **session** (never in the address) and returns the `oauth.telegram.org` address to send
   the browser to. The scopes are `openid profile` (the numeric id and the username) and
   `telegram:bot_access`, which lets the bot write to the person first, so reminders can arrive
   without them pressing Start.
2. Telegram sends the browser back to `/api/auth/telegram/callback`. `finish` checks that this is
   the same signed-in person and the same state (constant time), that the flow is under ten minutes
   old, exchanges the code *from the server* with the client secret and the PKCE verifier, and
   verifies the ID token completely: signature against Telegram's published keys (RS256 or ES256
   only, never `none` or a symmetric algorithm), issuer, audience (our client id), expiry and, when
   Telegram echoes it, the nonce (see `verify_id_token` for why a missing one is accepted). Then
   `linking.link_account` does the rest.

The numeric `id` claim is the Telegram account, not `sub` (which is Telegram's own opaque
identifier). Nothing is trusted that did not come out of a verified token. **None of this has run
against Telegram's real service**: the tests stub its three endpoints from its documentation.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from threading import Lock
from urllib.parse import urlencode

import jwt
import requests
from django.conf import settings
from jwt import PyJWKSet

from apps.accounts.models import User
from apps.core.exceptions import DomainError

from . import linking, util
from .models import LinkMethod

logger = logging.getLogger(__name__)

ISSUER = "https://oauth.telegram.org"
AUTH_URL = f"{ISSUER}/auth"
TOKEN_URL = f"{ISSUER}/token"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
SCOPE = "openid profile telegram:bot_access"
ALGORITHMS = ["RS256", "ES256"]
SESSION_KEY = "telegram_oidc"
FLOW_LIFETIME = 600  # seconds
TIMEOUT = 10
MAX_RESPONSE_BYTES = 256 * 1024  # the key set: far larger than any real one
MAX_TOKEN_RESPONSE_BYTES = 32 * 1024  # the token answer: a token or two, a few KB at most
KEYS_TTL = 3600
DECLINED_CODE = "access_denied"  # RFC 6749 4.1.2.1: the one error that means the person said no


class OidcError(Exception):
    """The login could not be completed. `reason` is a short slug the profile page words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _read_bounded(response, limit: int, reason: str) -> bytes:
    """The body of a response made with `stream=True`, read in pieces and refused with
    `OidcError(reason)` the moment it passes `limit` bytes: an answer far larger than any real one
    is never held."""
    body, size = [], 0
    for chunk in response.iter_content(8192):
        size += len(chunk)
        if size > limit:
            raise OidcError(reason)
        body.append(chunk)
    return b"".join(body)


def available() -> bool:
    return bool(
        settings.TELEGRAM_ENABLED
        and settings.TELEGRAM_OIDC_CLIENT_ID
        and settings.TELEGRAM_OIDC_CLIENT_SECRET
    )


def redirect_uri() -> str:
    return f"{settings.PUBLIC_BASE_URL}/api/auth/telegram/callback"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def start(request, user: User) -> str:
    """Begin a login for `user` and return the address to send the browser to."""
    linking.require_enabled()
    if not available():
        raise DomainError("Telegram login is not set up on this site.", "oidc_not_set_up", 409)
    if linking.account_for(user) is not None:
        raise DomainError(
            "Telegram is already linked. Unlink it first to link another.", "linked", 409
        )
    state, nonce, verifier = (secrets.token_urlsafe(n) for n in (32, 32, 48))
    request.session[SESSION_KEY] = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "user": user.pk,
        "started": int(time.time()),
    }
    query = urlencode(
        {
            "client_id": settings.TELEGRAM_OIDC_CLIENT_ID,
            "redirect_uri": redirect_uri(),
            "response_type": "code",
            "scope": SCOPE,
            "state": state,
            "nonce": nonce,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTH_URL}?{query}"


# --- Telegram's signing keys ---------------------------------------------------------------------
_keys_lock = Lock()
_keys: dict = {"set": None, "fetched": 0.0}


def _fetch_keys() -> PyJWKSet:
    try:
        with requests.get(JWKS_URL, timeout=TIMEOUT, stream=True) as response:
            if response.status_code != 200:
                raise OidcError("keys_unavailable")
            body = _read_bounded(response, MAX_RESPONSE_BYTES, "keys_unavailable")
        keys = PyJWKSet.from_json(body.decode("utf-8"))
    except OidcError:
        raise
    except Exception as exc:  # network, JSON, a key we cannot read: all the same to the person
        logger.warning("Telegram's signing keys could not be read: %s", type(exc).__name__)
        raise OidcError("keys_unavailable") from None
    return keys


def _signing_key(token: str, *, refresh: bool = False):
    """The key that signed `token`, from a cache of Telegram's published ones that is renewed hourly
    and once more when a token names a key we do not have (a rotation)."""
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.PyJWTError:
        raise OidcError("bad_token") from None
    with _keys_lock:
        stale = time.time() - _keys["fetched"] > KEYS_TTL
        if refresh or stale or _keys["set"] is None:
            _keys["set"] = _fetch_keys()
            _keys["fetched"] = time.time()
        for key in _keys["set"].keys:
            if key.key_id == kid:
                return key.key
    if not refresh:
        return _signing_key(token, refresh=True)
    raise OidcError("bad_token")


def reset_key_cache() -> None:
    with _keys_lock:
        _keys.update(set=None, fetched=0.0)


# --- The callback --------------------------------------------------------------------------------
@dataclass(frozen=True)
class Identity:
    telegram_id: int
    username: str


def _exchange(code: str, verifier: str) -> str:
    secret = settings.TELEGRAM_OIDC_CLIENT_SECRET
    basic = base64.b64encode(f"{settings.TELEGRAM_OIDC_CLIENT_ID}:{secret}".encode()).decode()
    try:
        with requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri(),
                "client_id": settings.TELEGRAM_OIDC_CLIENT_ID,
                "code_verifier": verifier,
            },
            headers={"Authorization": f"Basic {basic}"},
            timeout=TIMEOUT,
            stream=True,
        ) as response:
            if response.status_code != 200:
                raise OidcError("exchange_failed")
            raw = _read_bounded(response, MAX_TOKEN_RESPONSE_BYTES, "exchange_failed")
        body = json.loads(raw.decode("utf-8"))
    except (requests.RequestException, ValueError):  # not JSON, not UTF-8, or the connection broke
        raise OidcError("exchange_failed") from None
    token = body.get("id_token") if isinstance(body, dict) else None
    if not isinstance(token, str):
        raise OidcError("exchange_failed")
    return token


def verify_id_token(token: str, nonce: str) -> Identity:
    """Check an ID token completely and return who it is for."""
    key = _signing_key(token)
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience=settings.TELEGRAM_OIDC_CLIENT_ID,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "iss", "aud"]},
            leeway=30,
        )
    except jwt.PyJWTError:
        raise OidcError("bad_token") from None
    # OpenID Connect Core 3.1.3.7 makes the nonce mandatory in the ID token once one was sent, and
    # `start` sends one. This check is nevertheless lenient on purpose: Telegram's documentation
    # (https://core.telegram.org/bots/telegram-login, read 17 Dec 2026) describes a nonce only as
    # an option of its JavaScript library ("to be included in the resulting id_token"); the
    # authorisation request parameters of the redirect flow this module runs, and its example ID
    # token, list no nonce. Nothing has run against Telegram, and a strict check could refuse every
    # login if it does not echo one. So a token with NO nonce claim is accepted and one with a
    # WRONG nonce is refused. The state, the PKCE verifier and the single-use code already stop a
    # replayed redirect. Once a real login shows Telegram echoing it, make a missing one a failure
    # (`echoed is None` -> `bad_token`).
    echoed = claims.get("nonce")
    if echoed is not None and not _same(echoed, nonce):
        raise OidcError("bad_token")
    telegram_id = _account_id(claims.get("id"))
    if telegram_id is None:
        logger.warning(
            "Telegram ID token has no usable account id; "
            "claims received (names and kinds only): %s",
            _describe_claims(claims),
        )
        raise OidcError("no_account_id")
    username = claims.get("preferred_username")
    return Identity(
        telegram_id, linking.clean_username(username if isinstance(username, str) else "")
    )


MAX_ACCOUNT_ID = 2**63 - 1  # the largest a BigIntegerField holds: `TelegramAccount.telegram_id`


def _account_id(value) -> int | None:
    """The Telegram user id in an ID token's `id` claim, or None when it is not one.

    Telegram's documentation shows `id` as a JSON number. The first real login (17 Dec 2026) sent it
    as a string of ten digits (and `sub`, which is **not** the user id, as one of nineteen), so both
    forms are taken: a number, or the canonical decimal text of one. Canonical means ASCII digits
    only, no sign, no spaces and no leading zeros: Telegram sends no other spelling, so anything
    else is not an id that came from it, and is refused rather than interpreted. Either way the id
    must be positive and fit the database column."""
    if isinstance(value, str) and len(value) <= len(str(MAX_ACCOUNT_ID)) and util.is_number(value):
        number = int(value)
        value = number if str(number) == value else None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= MAX_ACCOUNT_ID:
        return None
    return value


_SAFE_CLAIM_NAME = re.compile(r"[A-Za-z0-9_:.-]{1,40}")
_MAX_CLAIMS_DESCRIBED = 30


def _describe_claims(claims: dict) -> str:
    """The names and kinds of an ID token's claims, **never a value**, for the log line of a token
    that holds no usable account id. Telegram's documentation names an `id` claim that its
    discovery document does not list, and nothing had run against the real service when this was
    written, so an operator needs to see what it really sends. A name that is not a short plain
    word is shown as `?` (a token is signed by Telegram, but a log line is not the place to trust
    it). Only for `id` and `sub`, a string of ASCII digits says so, with its length: that is what
    tells a number sent as text from an opaque word, and it reveals neither value."""
    parts = []
    for name, value in sorted(claims.items(), key=lambda item: str(item[0]))[
        :_MAX_CLAIMS_DESCRIBED
    ]:
        label = name if isinstance(name, str) and _SAFE_CLAIM_NAME.fullmatch(name) else "?"
        if value is None:
            kind = "null"
        elif isinstance(value, bool):
            kind = "bool"
        elif isinstance(value, int):
            kind = "int"
        elif isinstance(value, float):
            kind = "float"
        elif isinstance(value, str):
            kind = "str"
            if label in ("id", "sub") and util.is_number(value):
                kind = f"str(digits,{len(value)})"
        elif isinstance(value, list):
            kind = "list"
        elif isinstance(value, dict):
            kind = "object"
        else:
            kind = "other"
        parts.append(f"{label}:{kind}")
    if len(claims) > _MAX_CLAIMS_DESCRIBED:
        parts.append(f"(+{len(claims) - _MAX_CLAIMS_DESCRIBED} more)")
    return ", ".join(parts)


def _same(a, b) -> bool:
    """Whether two values are equal as text, in constant time. Compared as UTF-8 bytes:
    `hmac.compare_digest` raises `TypeError` for a `str` with a non-ASCII character, which a
    callback address such as `?state=%C3%A9` would turn into a 500 instead of a refusal."""
    return hmac.compare_digest(
        str(a).encode("utf-8", "surrogatepass"), str(b).encode("utf-8", "surrogatepass")
    )


def _error_code(value) -> str:
    """A provider's `error` code made safe to log: lower-case letters, digits and underscores, at
    most forty of them (RFC 6749 codes are short words), so nothing a visitor typed can shape a log
    line."""
    return re.sub(r"[^a-z0-9_]", "", str(value).lower())[:40] or "unknown"


def finish(request, params) -> linking.Linked:
    """Complete a login from the callback's query `params`; raises `OidcError` for anything wrong.
    The flow is burned first, whatever happens next."""
    flow = request.session.pop(SESSION_KEY, None)
    user = request.user
    if (
        not isinstance(flow, dict)
        or not getattr(user, "is_authenticated", False)
        or flow.get("user") != user.pk
        or time.time() - int(flow.get("started", 0)) > FLOW_LIFETIME
    ):
        raise OidcError("expired")
    error = params.get("error")
    if error:
        if error == DECLINED_CODE:
            raise OidcError("declined")
        # Anything else (invalid_request, unauthorized_client, server_error ...) is not the person's
        # choice: a client id or redirect address that Telegram does not know looks just like this.
        # Log only the short code, cut to what a code can hold, never its description.
        logger.warning("Telegram refused the login: error=%s", _error_code(error))
        raise OidcError("provider_error")
    state, code = params.get("state", ""), params.get("code", "")
    if not state or not code or not _same(state, flow["state"]):
        raise OidcError("bad_state")
    identity = verify_id_token(_exchange(code, flow["verifier"]), flow["nonce"])
    try:
        return linking.link_account(
            user,
            telegram_id=identity.telegram_id,
            username=identity.username,
            method=LinkMethod.OAUTH,
        )
    except DomainError as exc:
        raise OidcError(exc.code) from None
