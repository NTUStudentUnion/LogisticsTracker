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
   Telegram echoes it, the nonce. Then `linking.link_account` does the rest.

The numeric `id` claim is the Telegram account, not `sub` (which is Telegram's own opaque
identifier). Nothing is trusted that did not come out of a verified token. **None of this has run
against Telegram's real service**: the tests stub its three endpoints from its documentation.
"""

import base64
import hashlib
import hmac
import logging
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

from . import linking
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
MAX_RESPONSE_BYTES = 256 * 1024
KEYS_TTL = 3600


class OidcError(Exception):
    """The login could not be completed. `reason` is a short slug the profile page words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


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
            body, size = [], 0
            for chunk in response.iter_content(8192):
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:  # far larger than any key set: not Telegram's answer
                    raise OidcError("keys_unavailable")
                body.append(chunk)
        keys = PyJWKSet.from_json(b"".join(body).decode("utf-8"))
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
        response = requests.post(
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
        )
        body = response.json()
    except (requests.RequestException, ValueError):
        raise OidcError("exchange_failed") from None
    token = body.get("id_token") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(token, str):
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
    echoed = claims.get("nonce")
    if echoed is not None and not hmac.compare_digest(str(echoed), nonce):
        raise OidcError("bad_token")
    telegram_id = claims.get("id")
    if isinstance(telegram_id, bool) or not isinstance(telegram_id, int) or telegram_id <= 0:
        raise OidcError("no_account_id")
    username = claims.get("preferred_username")
    return Identity(
        telegram_id, linking.clean_username(username if isinstance(username, str) else "")
    )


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
    if params.get("error"):
        raise OidcError("declined")
    state, code = params.get("state", ""), params.get("code", "")
    if not state or not code or not hmac.compare_digest(str(state), str(flow["state"])):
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
