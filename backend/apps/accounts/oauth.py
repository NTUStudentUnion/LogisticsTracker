"""OAuth 2.1 for the MCP endpoint: an assistant signs in as a person instead of being handed a key.

This is the server half of what MCP clients such as Claude's connectors expect (the MCP
authorization specification: RFC 9728 and RFC 8414 discovery, RFC 7591 registration, the
authorisation code with PKCE, refresh tokens). It adds **no new kind of power**: what comes out
of it is an `AccessToken` row, exactly like a key a person makes by hand, so the endpoint, the
permission rules (the owner's *current* role, narrowed by the scope), the audit `via` label and the
rate limit are the ones keys already have. The differences are in how it is obtained and how long
it lasts:

- the person approves it on a consent screen and **chooses** what it may do, *read only* or
  *read and act* (the same two scopes as a key, and the same *read only* default);
- the assistant's access token lasts an hour and is renewed with a refresh token that is replaced
  each time it is used (a copied one is spotted the second time it appears, and the connection is
  revoked);
- a connection ends 90 days after it was approved, whatever it is doing. There is no connection that
  never expires, as there is no such key.

The web side of the consent (the session-only endpoints and the screen) is in `oauth_api.py` and the
SPA; the protocol endpoints (`/api/oauth/register`, `/token`, `/revoke`, and the two discovery
documents) are plain Django views in `apps/mcp/oauth_views.py`, which call this module. Everything
that has a rule in it lives here so the two cannot disagree.

Secrets (an authorisation code, a refresh token, an access token) exist in memory here and in the
response that hands them out. Only their SHA-256 digests are stored, the functions that hold them
hide their locals from Django's error reports, and none of them is ever put into an exception, a log
line or an audit entry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, Max, OuterRef, Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps import audit
from apps.core.exceptions import Conflict, DomainError

from . import tokens
from .models import (
    AccessToken,
    OAuthClient,
    OAuthCode,
    OAuthConnection,
    TokenScope,
    User,
)

ACCESS_TOKEN_LIFETIME = timedelta(hours=1)
CODE_LIFETIME = timedelta(minutes=2)
CONNECTION_LIFETIME = timedelta(days=90)
# A refresh token that has just been replaced may be presented again for this long and is taken for
# a retry, not a copy: a client that lost the response to its refresh (a dropped connection, a
# timeout) asks again with the token it still holds, and two of its workers may refresh at the same
# moment. After it, presenting a replaced token revokes the connection. 60 seconds is longer than a
# typical client timeout plus its first back-off, and short enough that a copied token is forgiven
# for a minute only.
REFRESH_RETRY_GRACE = timedelta(seconds=60)
# At most this many assistants may be connected to one person at a time. Approving an assistant that
# is already connected replaces its connection, so it does not count twice.
MAX_ACTIVE_CONNECTIONS = 10

# Registration is open to anyone who can reach the server (that is what dynamic registration is), so
# what it will hold is bounded: how many clients exist, how long one that nobody ever approved is
# kept, and how big each is. A client a person has connected is never removed to make room.
MAX_CLIENTS = 5000
# A real assistant registers and the person approves it within minutes, so a client nobody approved
# in half a day was abandoned (or is junk) and is removed.
UNAPPROVED_CLIENT_LIFETIME = timedelta(hours=12)
# Each registration removes at most this many clients (the expired ones, and, when the table is
# full, the oldest unapproved ones), so its work stays small whatever is in the table.
CLIENT_CLEANUP_BATCH = 20
CLIENT_NAME_MAX_LENGTH = OAuthClient._meta.get_field("name").max_length
MAX_REDIRECT_URIS = 5
MAX_REDIRECT_URI_LENGTH = 512
MAX_PARAMETER_LENGTH = 2000

SCOPE_READ = "mcp:read"
SCOPE_ACT = "mcp:act"
SCOPES_SUPPORTED = (SCOPE_READ, SCOPE_ACT)

# The permissions that let a connection (or a key) change something. A role holding none of them can
# only look, whatever is chosen on the consent screen, and the screen says so.
ACTION_CODES = ("loans.request", "loans.manage", "storage.request", "storage.manage")

DEFAULT_CLIENT_NAME = "Unnamed assistant"
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# Schemes that must never be somewhere a person is sent. Anything else that is not http(s) is taken
# as an app's own scheme (Cursor and VS Code use `cursor://` and `vscode://`), which is how a
# desktop app receives the answer (RFC 8252).
FORBIDDEN_SCHEMES = frozenset(
    {"javascript", "data", "file", "vbscript", "about", "blob", "ftp", "ws", "wss", "mailto", "tel"}
)

_SCHEME = re.compile(r"\A[a-z][a-z0-9+.-]*\Z")
_CHALLENGE = re.compile(r"\A[A-Za-z0-9_-]{43,128}\Z")
_VERIFIER = re.compile(r"\A[A-Za-z0-9._~-]{43,128}\Z")


class OAuthError(Exception):
    """A refusal from the registration, token or revocation endpoint, in RFC 6749's shape: `error`
    is the short code a client acts on, `description` is for the person reading a log."""

    def __init__(self, error: str, description: str, status: int = 400):
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status


class AuthorizationProblem(Exception):
    """Why an authorisation request cannot go ahead.

    `return_url` is the client's redirect address with the error added, set only once the client and
    that address are known to be genuine (an unknown client, or an address it did not register, is
    never sent anywhere, so it could not be made to redirect to a place of an attacker's choosing).
    Without it the problem is shown on the page."""

    def __init__(self, error: str, description: str, *, return_url: str | None = None):
        super().__init__(description)
        self.error = error
        self.description = description
        self.return_url = return_url


@dataclass(frozen=True)
class TokenGrant:
    """What the token endpoint hands out. The secrets are left out of repr()."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int
    scope: str


@dataclass(frozen=True)
class AuthorizationRequest:
    """A checked request to connect an assistant: the client, where it asked to be sent back to, and
    what it asked for. Nothing here is a decision yet."""

    client: OAuthClient
    redirect_uri: str
    state: str
    code_challenge: str
    requested_scopes: tuple[str, ...]


# --- Addresses and discovery documents ----------------------------------------------------------
def issuer() -> str:
    return settings.PUBLIC_BASE_URL


def resource_url() -> str:
    """The MCP endpoint, as an assistant is configured with it."""
    return f"{issuer()}/api/mcp"


def protected_resource_metadata_url() -> str:
    """Where a `401` tells an assistant to look (RFC 9728: the well-known path, then the resource's
    own path)."""
    return f"{issuer()}/.well-known/oauth-protected-resource/api/mcp"


def protected_resource_metadata() -> dict:
    return {
        "resource": resource_url(),
        "resource_name": "NTUSU Logistics Tracker",
        "authorization_servers": [issuer()],
        "bearer_methods_supported": ["header"],
        "scopes_supported": list(SCOPES_SUPPORTED),
    }


def authorization_server_metadata() -> dict:
    base = issuer()
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/api/oauth/token",
        "registration_endpoint": f"{base}/api/oauth/register",
        "revocation_endpoint": f"{base}/api/oauth/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(SCOPES_SUPPORTED),
        "authorization_response_iss_parameter_supported": True,
        "service_documentation": f"{base}/settings/assistant-tutorial",
    }


def scope_string(scope: str) -> str:
    """The OAuth scope words for what a connection may do."""
    return f"{SCOPE_READ} {SCOPE_ACT}" if scope == TokenScope.READ_WRITE else SCOPE_READ


# --- Redirect addresses -------------------------------------------------------------------------
def _loopback(parts) -> bool:
    return parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS


def clean_redirect_uri(value: object) -> str:
    """`value` if it is somewhere an assistant may be sent back to, else an `OAuthError`.

    https anywhere; http only to the same computer (a desktop assistant listens on a loopback port);
    otherwise the app's own scheme. No fragment, no login in the address, no control characters."""
    problem = OAuthError("invalid_redirect_uri", "A redirect address is not acceptable.")
    if not isinstance(value, str) or not value or len(value) > MAX_REDIRECT_URI_LENGTH:
        raise problem
    if any(char.isspace() or not char.isprintable() for char in value) or "#" in value:
        raise problem
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018  (raises ValueError for a port that is not a number)
    except ValueError:
        raise problem from None
    scheme = parts.scheme
    if not _SCHEME.match(scheme):
        raise problem
    if scheme in ("http", "https"):
        if not parts.hostname or parts.username is not None or parts.password is not None:
            raise problem
        if scheme == "http" and not _loopback(parts):
            raise OAuthError(
                "invalid_redirect_uri",
                "Redirect addresses must use https (or be on this computer).",
            )
    elif scheme in FORBIDDEN_SCHEMES or not (parts.netloc or parts.path):
        raise problem
    return value


def redirect_uri_allowed(client: OAuthClient, candidate: str) -> bool:
    """Whether `candidate` is one of the client's registered addresses, compared exactly. The one
    allowance is a loopback address, whose port may differ (RFC 8252 section 7.3: a desktop
    assistant listens on whichever port is free)."""
    for registered in client.redirect_uris:
        if candidate == registered:
            return True
        a, b = urlsplit(registered), urlsplit(candidate)
        if (
            _loopback(a)
            and _loopback(b)
            and a.hostname == b.hostname
            and a.path == b.path
            and a.query == b.query
        ):
            return True
    return False


def redirect_label(uri: str) -> str:
    """Where an answer would go, as a person should read it on the consent screen: the host for a
    web address, the app's scheme for an app."""
    parts = urlsplit(uri)
    if parts.scheme in ("http", "https"):
        return parts.netloc
    return f"{parts.scheme}://{parts.netloc}" if parts.netloc else f"{parts.scheme}:"


def is_this_computer(uri: str) -> bool:
    return _loopback(urlsplit(uri))


def redirect_url(redirect_uri: str, *, state: str = "", **params: str) -> str:
    """The client's redirect address with `params` (and `state`, and `iss`, RFC 9207) added to its
    query, which keeps whatever query it already had."""
    parts = urlsplit(redirect_uri)
    query = parse_qsl(parts.query, keep_blank_values=True) + list(params.items())
    if state:
        query.append(("state", state))
    query.append(("iss", issuer()))
    return urlunsplit(parts._replace(query=urlencode(query)))


# --- Registration (RFC 7591) --------------------------------------------------------------------
def clean_client_name(value: object) -> str:
    """A name a person can read: printable characters only, one line, at most 60 characters."""
    text = value if isinstance(value, str) else ""
    text = " ".join("".join(char for char in text if char.isprintable()).split())
    return text[:CLIENT_NAME_MAX_LENGTH].strip() or DEFAULT_CLIENT_NAME


def _unapproved_clients(now):
    """Clients that may be removed to keep the table small: nobody has ever approved them (no
    connection, past or present) and no authorisation code of theirs is still in flight."""
    return OAuthClient.objects.filter(
        ~Exists(OAuthConnection.objects.filter(client=OuterRef("pk"))),
        ~Exists(OAuthCode.objects.filter(client=OuterRef("pk"), expires_at__gt=now)),
    )


def _remove_clients(clients, limit: int) -> None:
    """Delete the oldest `limit` of `clients`. A client whose row somebody holds (a person approving
    it at this moment: `approve` locks it) is skipped, never waited for."""
    ids = list(
        clients.select_for_update(skip_locked=True, of=("self",))
        .order_by("created_at", "id")
        .values_list("pk", flat=True)[:limit]
    )
    if ids:
        OAuthClient.objects.filter(pk__in=ids).delete()


def register_client(metadata: Mapping) -> OAuthClient:
    """Register an assistant app. Only public clients that use PKCE, and only the details that
    matter (a name and where to send people back to) are kept; anything else is ignored."""
    uris = metadata.get("redirect_uris")
    if not isinstance(uris, list) or not uris:
        raise OAuthError("invalid_redirect_uri", "redirect_uris must be a list of addresses.")
    if len(uris) > MAX_REDIRECT_URIS:
        raise OAuthError(
            "invalid_redirect_uri", f"Register at most {MAX_REDIRECT_URIS} redirect addresses."
        )
    cleaned = list(dict.fromkeys(clean_redirect_uri(uri) for uri in uris))

    method = metadata.get("token_endpoint_auth_method", "none")
    if method != "none":
        raise OAuthError(
            "invalid_client_metadata", "Only public clients are supported: use 'none'."
        )
    grants = metadata.get("grant_types", ["authorization_code"])
    if (
        not isinstance(grants, list)
        or "authorization_code" not in grants
        or not set(grants) <= {"authorization_code", "refresh_token"}
    ):
        raise OAuthError(
            "invalid_client_metadata",
            "grant_types may hold only authorization_code and refresh_token.",
        )
    if metadata.get("response_types", ["code"]) != ["code"]:
        raise OAuthError("invalid_client_metadata", "response_types must be ['code'].")

    now = timezone.now()
    with transaction.atomic():
        _remove_clients(
            _unapproved_clients(now).filter(created_at__lt=now - UNAPPROVED_CLIENT_LIFETIME),
            CLIENT_CLEANUP_BATCH,
        )
        total = OAuthClient.objects.count()
        if total >= MAX_CLIENTS:
            # Full: make room by removing the oldest clients nobody has approved, so that filling
            # the table with junk cannot keep a real assistant from registering. Only when every
            # client is in use is the answer "try later".
            room = min(total - MAX_CLIENTS + 1, CLIENT_CLEANUP_BATCH)
            _remove_clients(_unapproved_clients(now), room)
        client = None
        if OAuthClient.objects.count() < MAX_CLIENTS:
            client = OAuthClient.objects.create(
                client_id=secrets.token_urlsafe(24),
                name=clean_client_name(metadata.get("client_name")),
                redirect_uris=cleaned,
            )
    if client is None:  # raised after the commit, so the clearing that was done is kept
        raise OAuthError(
            "temporarily_unavailable", "Too many assistants are registered. Try later.", 503
        )
    return client


# --- The authorisation request and the person's answer ------------------------------------------
def _find_client(client_id: object) -> OAuthClient | None:
    if not isinstance(client_id, str) or not client_id or len(client_id) > 128:
        return None
    return OAuthClient.objects.filter(client_id=client_id).first()


def _text(params: Mapping, name: str) -> str:
    value = params.get(name)
    return value if isinstance(value, str) else ""


def parse_authorization_request(params: Mapping) -> AuthorizationRequest:
    """Check what the assistant sent (the query of `/oauth/authorize`).

    The client and its redirect address are checked first, and a problem with either is shown to the
    person and never redirected. Every later problem is an error the client can be told about."""
    client = _find_client(_text(params, "client_id"))
    if client is None:
        raise AuthorizationProblem(
            "invalid_request",
            "This link did not come from an assistant we know. Start again from the assistant.",
        )
    redirect_uri = _text(params, "redirect_uri")
    if not redirect_uri or not redirect_uri_allowed(client, redirect_uri):
        raise AuthorizationProblem(
            "invalid_request",
            "This link asks to send you somewhere the assistant did not register. "
            "Start again from the assistant.",
        )
    state = _text(params, "state")

    def refuse(error: str, description: str) -> AuthorizationProblem:
        url = redirect_url(redirect_uri, state=state, error=error, error_description=description)
        return AuthorizationProblem(error, description, return_url=url)

    if len(state) > MAX_PARAMETER_LENGTH:
        raise refuse("invalid_request", "The state value is too long.")
    if _text(params, "response_type") != "code":
        raise refuse("unsupported_response_type", "Only response_type=code is supported.")
    challenge = _text(params, "code_challenge")
    if not _CHALLENGE.match(challenge) or _text(params, "code_challenge_method") != "S256":
        raise refuse("invalid_request", "PKCE with code_challenge_method=S256 is required.")
    resource = _text(params, "resource")
    if resource and resource.rstrip("/") != resource_url():
        raise refuse("invalid_target", "That is not the address of this server's MCP endpoint.")
    words = _text(params, "scope")[:MAX_PARAMETER_LENGTH].split()
    asked = tuple(word for word in words if word in SCOPES_SUPPORTED)
    return AuthorizationRequest(client, redirect_uri, state, challenge, asked)


def _active_connections(user: User, now):
    return OAuthConnection.objects.filter(user=user, revoked_at__isnull=True, expires_at__gt=now)


def connection_count(user: User, request: AuthorizationRequest) -> tuple[int, bool]:
    """How many other assistants the person has connected, and whether this one already is (so that
    approving it again replaces the old connection rather than adding one)."""
    active = _active_connections(user, timezone.now())
    others = active.exclude(client=request.client).count()
    return others, active.filter(client=request.client).exists()


@transaction.atomic
@sensitive_variables()
def approve(user: User, request: AuthorizationRequest, scope: str) -> str:
    """The person said yes, to `scope` (their choice, whatever the assistant asked for). Returns the
    address to send the browser to: the client's, with a one-off code."""
    if scope not in TokenScope.values:
        raise DomainError("Choose either read only or read and act.", code="bad_scope")
    User.objects.select_for_update().get(pk=user.pk)  # two approvals made together count once
    # Hold the client's row, so that registration cannot remove an unapproved client from under
    # this approval (it skips a row that is held); one removed a moment ago is refused cleanly.
    if not OAuthClient.objects.select_for_update().filter(pk=request.client.pk).first():
        raise DomainError(
            "This assistant is no longer registered. Start again from the assistant.",
            code="unknown_client",
        )
    others, _ = connection_count(user, request)
    if others >= MAX_ACTIVE_CONNECTIONS:
        raise Conflict(
            f"You already have {MAX_ACTIVE_CONNECTIONS} assistants connected. Disconnect one you "
            "no longer use on your profile page, then try again.",
            code="connection_limit",
        )
    now = timezone.now()
    OAuthCode.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    code = tokens.generate_secret(tokens.CODE_PREFIX)
    OAuthCode.objects.create(
        code_hash=tokens.hash_token(code),
        client=request.client,
        user=user,
        scope=scope,
        redirect_uri=request.redirect_uri,
        code_challenge=request.code_challenge,
        expires_at=now + CODE_LIFETIME,
    )
    return redirect_url(request.redirect_uri, state=request.state, code=code)


def deny(request: AuthorizationRequest) -> str:
    """The person said no (or pressed Cancel): the client is told, in the standard way."""
    return redirect_url(
        request.redirect_uri,
        state=request.state,
        error="access_denied",
        error_description="The person said no.",
    )


# --- The token endpoint -------------------------------------------------------------------------
def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _invalid_grant(description: str) -> OAuthError:
    return OAuthError("invalid_grant", description)


@sensitive_variables()
def exchange_code(
    *, client_id: str, code: str, redirect_uri: str, code_verifier: str
) -> TokenGrant:
    """Trade an authorisation code (with the PKCE verifier that matches its challenge) for tokens.

    A code works once. Using it up, even with a wrong verifier, burns it, so a stolen code cannot
    be tried repeatedly; and presenting it again after it worked revokes the connection it made,
    because that means somebody else has a copy."""
    # The work is done in one transaction that *returns* a refusal rather than raising it: a raised
    # error would roll the transaction back, and with it the burning of the code or the revoking.
    with transaction.atomic():
        outcome = _exchange(client_id, code, redirect_uri, code_verifier)
    if isinstance(outcome, OAuthError):
        raise outcome
    return outcome


@sensitive_variables()
def _exchange(
    client_id: str, code: str, redirect_uri: str, code_verifier: str
) -> TokenGrant | OAuthError:
    client = _find_client(client_id)
    if client is None:
        return OAuthError("invalid_client", "Unknown client.")
    if not tokens.has_secret_format(code, tokens.CODE_PREFIX):
        return _invalid_grant("The code is not valid.")
    row = (
        OAuthCode.objects.select_for_update(of=("self",))
        .select_related("user__role")
        .filter(code_hash=tokens.hash_token(code))
        .first()
    )
    if row is None or row.client_id != client.pk:
        return _invalid_grant("The code is not valid.")
    now = timezone.now()
    if row.used_at is not None:
        if row.connection_id is not None:
            connection = OAuthConnection.objects.select_for_update().get(pk=row.connection_id)
            _revoke(connection, now, actor=row.user, why="its code was used twice")
        return _invalid_grant("The code has already been used.")
    row.used_at = now  # burned from here on, whatever happens next
    row.save(update_fields=["used_at"])

    if row.expires_at <= now:
        return _invalid_grant("The code has expired.")
    if redirect_uri != row.redirect_uri:
        return _invalid_grant("redirect_uri does not match the authorisation request.")
    verifier_ok = _VERIFIER.match(code_verifier or "") is not None
    if not verifier_ok or not hmac.compare_digest(_s256(code_verifier), row.code_challenge):
        return _invalid_grant("The PKCE code_verifier does not match.")
    if not row.user.is_active:
        return _invalid_grant("The person's account is not active.")

    user = User.objects.select_for_update().get(pk=row.user_id)
    active = _active_connections(user, now)
    for earlier in active.filter(client=client):  # approving again replaces the old connection
        _revoke(earlier, now, actor=user, why="replaced by a new connection")
    if active.exclude(client=client).count() >= MAX_ACTIVE_CONNECTIONS:
        return _invalid_grant("There are too many assistants connected to this account.")

    connection = OAuthConnection.objects.create(
        user=user,
        client=client,
        scope=row.scope,
        prefix=secrets.token_urlsafe(6)[:8],
        expires_at=now + CONNECTION_LIFETIME,
    )  # no refresh token yet: _issue sets the first
    row.connection = connection
    row.save(update_fields=["connection"])
    audit.record(
        user,
        "oauth.connected",
        connection,
        f'Connected "{client.name}" ({TokenScope(row.scope).label.lower()})',
        {"scope": row.scope, "expires_at": connection.expires_at.isoformat()},
    )
    return _issue(connection, now, previous=None, alternate=None)


@sensitive_variables()
def refresh(*, client_id: str, refresh_token: str) -> TokenGrant:
    """Trade a refresh token for a new access token and a new refresh token.

    The old refresh token stops working, except for a minute (`REFRESH_RETRY_GRACE`) in which it is
    taken for a retry of a request whose answer never arrived. Presented again after that, it was
    copied (the real assistant now holds a newer one), so the whole connection is revoked."""
    with transaction.atomic():  # returns a refusal rather than raising it: see exchange_code
        outcome = _refresh(client_id, refresh_token)
    if isinstance(outcome, OAuthError):
        raise outcome
    return outcome


@sensitive_variables()
def _refresh(client_id: str, raw: str) -> TokenGrant | OAuthError:
    """What a refresh token may do, given where it stands in its connection's history.

    A connection remembers up to four things: `refresh_hash` (the token it expects),
    `previous_refresh_hash` (the one that token replaced) with `refresh_rotated_at` (when), and
    `alternate_refresh_hash` (a second token that is also good, which exists only after a retry).
    Under the connection's row lock:

    - the expected token, or the alternate: a normal rotation. A new token replaces them, the one
      used becomes the previous one, and the other (if any) is forgotten;
    - the previous token within the grace period: a retry. The answer is a fresh pair, and the
      token the lost answer carried stays good as the alternate, because the client may have
      received it after all (the two-workers case). The previous token and its time are left as
      they were, so the grace period is counted from the rotation that replaced it, not renewed
      by retries;
    - the previous token later: a copy, so the connection is revoked;
    - anything else: nothing is issued, and nothing is revoked.
    """
    if not tokens.has_secret_format(raw, tokens.REFRESH_PREFIX):
        return _invalid_grant("The refresh token is not valid.")
    digest = tokens.hash_token(raw)
    found = (
        OAuthConnection.objects.filter(
            Q(refresh_hash=digest)
            | Q(alternate_refresh_hash=digest)
            | Q(previous_refresh_hash=digest)
        )
        .values_list("pk", flat=True)
        .first()
    )
    if found is None:
        return _invalid_grant("The refresh token is not valid.")
    # Judged only once the row is held, from the row as it is then: two requests with the same token
    # queue here, and the second sees what the first did.
    connection = (
        OAuthConnection.objects.select_for_update(of=("self",))
        .select_related("client", "user__role")
        .get(pk=found)
    )
    if connection.client.client_id != client_id or connection.revoked_at is not None:
        return _invalid_grant("The refresh token is not valid.")
    now = timezone.now()
    ended = connection.expires_at <= now or not connection.user.is_active
    ended_message = "The connection has ended. Connect the assistant again."

    if digest in (connection.refresh_hash, connection.alternate_refresh_hash):
        if ended:
            return _invalid_grant(ended_message)
        return _issue(connection, now, previous=digest, alternate=None)
    if digest != connection.previous_refresh_hash:
        return _invalid_grant("The refresh token is not valid.")  # changed while we waited
    rotated = connection.refresh_rotated_at
    # (No lower bound: another instance's clock a little ahead must not turn a retry into a copy.)
    if rotated is None or now > rotated + REFRESH_RETRY_GRACE:
        _revoke(connection, now, actor=connection.user, why="a refresh token was used twice")
        return _invalid_grant("The refresh token was already used. Connect the assistant again.")
    if ended:
        return _invalid_grant(ended_message)
    return _issue(
        connection,
        now,
        previous=digest,
        alternate=connection.refresh_hash,
        rotated_at=rotated,
    )


@sensitive_variables()
def _issue(
    connection: OAuthConnection,
    now,
    *,
    previous: str | None,
    alternate: str | None,
    rotated_at=None,
) -> TokenGrant:
    """New tokens for a connection: an access token (an `AccessToken` row, so the MCP endpoint takes
    it like any key) and a refresh token that becomes the expected one.

    `previous` and `alternate` are what the caller says to remember (see `_refresh`), and
    `rotated_at` is when `previous` was replaced (now, unless a retry keeps the time of the
    rotation it answers)."""
    access = tokens.generate_token()
    refresh_token = tokens.generate_secret(tokens.REFRESH_PREFIX)
    connection.previous_refresh_hash = previous
    connection.alternate_refresh_hash = alternate
    connection.refresh_hash = tokens.hash_token(refresh_token)
    connection.refresh_rotated_at = rotated_at or now
    connection.save(
        update_fields=[
            "refresh_hash",
            "previous_refresh_hash",
            "alternate_refresh_hash",
            "refresh_rotated_at",
        ]
    )
    expires_at = min(now + ACCESS_TOKEN_LIFETIME, connection.expires_at)
    AccessToken.objects.create(
        user=connection.user,
        name=connection.client.name,
        token_hash=tokens.hash_token(access),
        prefix=connection.prefix,
        scope=connection.scope,
        expires_at=expires_at,
        connection=connection,
    )
    # Housekeeping: an hour's access tokens that ran out a day ago are of no use to anyone.
    AccessToken.objects.filter(
        connection=connection, expires_at__lt=now - timedelta(days=1)
    ).delete()
    return TokenGrant(
        access_token=access,
        refresh_token=refresh_token,
        expires_in=max(1, int((expires_at - now).total_seconds())),
        scope=scope_string(connection.scope),
    )


# --- Ending a connection ------------------------------------------------------------------------
def _revoke(connection: OAuthConnection, now, *, actor: User, why: str = "") -> None:
    """Switch a connection and every access token it issued off, for good. Does nothing if it is
    already off. The caller holds the connection's row."""
    if connection.revoked_at is not None:
        return
    connection.revoked_at = now
    connection.refresh_hash = None
    connection.previous_refresh_hash = None
    connection.alternate_refresh_hash = None
    connection.save(
        update_fields=[
            "revoked_at",
            "refresh_hash",
            "previous_refresh_hash",
            "alternate_refresh_hash",
        ]
    )
    AccessToken.objects.filter(connection=connection, revoked_at__isnull=True).update(
        revoked_at=now
    )
    label = TokenScope(connection.scope).label.lower()
    summary = f'Disconnected "{connection.client.name}" ({label})'
    audit.record(
        actor,
        "oauth.disconnected",
        connection,
        f"{summary}: {why}" if why else summary,
        {"scope": connection.scope},
    )


@transaction.atomic
def disconnect(connection: OAuthConnection, actor: User) -> OAuthConnection:
    """The person ends a connection from their profile page. Doing it twice changes nothing."""
    if connection.user_id != actor.pk:
        raise DomainError(
            "You can only disconnect your own assistants.", code="not_yours", status_code=403
        )
    locked = (
        OAuthConnection.objects.select_for_update(of=("self",))
        .select_related("client")
        .get(pk=connection.pk)
    )
    _revoke(locked, timezone.now(), actor=actor)
    return locked


@transaction.atomic
@sensitive_variables()
def revoke_by_token(raw: object, client_id: object) -> None:
    """RFC 7009: the assistant says it is done with a token. Revokes the whole connection when the
    token is one of this client's access or refresh tokens; says nothing either way, so the
    endpoint cannot be used to find out whether a token exists."""
    connection = None
    if tokens.has_token_format(raw):
        row = (
            AccessToken.objects.select_related("connection")
            .filter(token_hash=tokens.hash_token(raw), connection__isnull=False)
            .first()
        )
        connection = row.connection if row else None
    elif tokens.has_secret_format(raw, tokens.REFRESH_PREFIX):
        digest = tokens.hash_token(raw)
        connection = OAuthConnection.objects.filter(
            Q(refresh_hash=digest) | Q(alternate_refresh_hash=digest)
        ).first()
    if connection is None:
        return
    locked = (
        OAuthConnection.objects.select_for_update(of=("self",))
        .select_related("client", "user")
        .get(pk=connection.pk)
    )
    if locked.client.client_id == client_id:
        _revoke(locked, timezone.now(), actor=locked.user, why="the assistant disconnected itself")


def listed_connections(user: User):
    """The person's connections that are still working, newest first, each with when any of its
    access tokens was last used."""
    return (
        _active_connections(user, timezone.now())
        .select_related("client")
        .annotate(last_used_at=Max("access_tokens__last_used_at"))
        .order_by("-created_at", "-id")
    )
