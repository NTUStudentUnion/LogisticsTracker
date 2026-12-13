"""Who may sign in, and the personal access tokens people use to let an AI assistant act as them.

Sign-in is invite-only: a Microsoft account is accepted only if an administrator has already
registered its email (or it was bound to an invited user before).

Personal access tokens (the bottom of this file) are created by a signed-in person, shown once,
stored only as a hash and usable only at the MCP endpoint. The raw token must never reach a log, an
exception message, an audit entry or any response except the one that creates it: nothing here
formats it into text, and the functions that hold it hide their variables from Django's error
reports.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps import audit
from apps.core.exceptions import Conflict, DomainError

from . import tokens
from .models import AccessToken, TokenScope, User


class SignInError(StrEnum):
    NOT_INVITED = "not_invited"
    INACTIVE = "inactive"
    ACCOUNT_MISMATCH = "account_mismatch"
    NO_EMAIL = "no_email"


@dataclass(frozen=True)
class SignInResult:
    user: User | None = None
    error: SignInError | None = None


def candidate_emails(claims: dict) -> list[str]:
    """Emails an Entra ID token may carry, most specific first, lower-cased and de-duplicated."""
    values = [
        claims.get("email"),
        claims.get("preferred_username"),
        claims.get("upn"),
        *(claims.get("emails") or []),
    ]
    seen: list[str] = []
    for value in values:
        if isinstance(value, str) and "@" in value:
            value = value.strip().lower()
            if value not in seen:
                seen.append(value)
    return seen


@transaction.atomic
def resolve_microsoft_sign_in(claims: dict) -> SignInResult:
    """Map verified ID-token claims to an invited user, binding the Microsoft `oid` on first use."""
    oid = str(claims.get("oid") or claims.get("sub") or "")
    emails = candidate_emails(claims)
    if not oid or not emails:
        return SignInResult(error=SignInError.NO_EMAIL)

    user = User.objects.select_for_update().filter(microsoft_oid=oid).first()
    if user is None:
        for email in emails:
            user = User.objects.select_for_update().filter(email__iexact=email).first()
            if user:
                break
        if user is None:
            return SignInResult(error=SignInError.NOT_INVITED)
        if user.microsoft_oid and user.microsoft_oid != oid:
            # The invited email is already bound to a different Microsoft identity.
            return SignInResult(error=SignInError.ACCOUNT_MISMATCH)
        user.microsoft_oid = oid

    if not user.is_active:
        return SignInResult(error=SignInError.INACTIVE)

    name = str(claims.get("name") or "").strip()
    if name and (not user.display_name or user.display_name == user.email.split("@")[0]):
        user.display_name = name[:120]
    user.save()
    audit.record(user, "auth.sign_in", user, f"{user.email} signed in with Microsoft")
    return SignInResult(user=user)


# --- Personal access tokens -----------------------------------------------------------------------
MAX_ACTIVE_TOKENS = 10
# The lifetimes offered to people, in days. There is deliberately no "never expires".
TOKEN_EXPIRY_DAYS = (30, 90, 365)
DEFAULT_TOKEN_EXPIRY_DAYS = 90
TOKEN_NAME_MAX_LENGTH = AccessToken._meta.get_field("name").max_length
# `last_used_at` is written at most this often per token, so a busy assistant does not make every
# call a write.
LAST_USED_RESOLUTION = timedelta(minutes=1)


@dataclass(frozen=True)
class IssuedToken:
    """A freshly created token together with its secret, which is shown to the person once."""

    token: AccessToken
    # Left out of repr() so the pair cannot leak through a log line or a debugger's summary.
    secret: str = field(repr=False)


def clean_token_name(name: str | None) -> str:
    """The trimmed name, or a DomainError saying what is wrong with it."""
    name = (name or "").strip()
    if not name:
        raise DomainError(
            "Give the key a name so you can recognise it later.", code="name_required"
        )
    if len(name) > TOKEN_NAME_MAX_LENGTH:
        raise DomainError(
            f"Keep the key's name to {TOKEN_NAME_MAX_LENGTH} characters or fewer.",
            code="name_too_long",
        )
    if tokens.TOKEN_PREFIX in name:
        # Someone pasted the key into the wrong box. The name is shown in lists and written to the
        # audit log, so refusing it keeps the secret out of both.
        raise DomainError(
            "That looks like the key itself. Name it after where it is used, such as "
            "'Laptop assistant'.",
            code="name_looks_like_key",
        )
    return name


@transaction.atomic
@sensitive_variables()
def create_token(
    user: User,
    *,
    name: str,
    scope: str = TokenScope.READ,
    expires_in_days: int = DEFAULT_TOKEN_EXPIRY_DAYS,
) -> IssuedToken:
    """Create a token for `user` and return it with its secret. The secret exists only here."""
    name = clean_token_name(name)
    if scope not in TokenScope.values:
        raise DomainError("Choose either read only or read and act.", code="bad_scope")
    scope = TokenScope(scope).value
    if expires_in_days not in TOKEN_EXPIRY_DAYS:
        choices = ", ".join(str(days) for days in TOKEN_EXPIRY_DAYS)
        raise DomainError(f"Choose an expiry of {choices} days.", code="bad_expiry")

    # Lock the owner's row so two requests made together cannot both slip under the limit.
    User.objects.select_for_update().get(pk=user.pk)
    now = timezone.now()
    # Only the keys a person made: the short-lived tokens of an assistant that signed in (see
    # `oauth.py`) have a limit of their own.
    keys = AccessToken.objects.filter(user=user, connection__isnull=True)
    if keys.active(now).count() >= MAX_ACTIVE_TOKENS:
        raise Conflict(
            f"You already have {MAX_ACTIVE_TOKENS} active keys. Revoke one you no longer use "
            "before creating another.",
            code="token_limit",
        )

    secret = tokens.generate_token()
    token = AccessToken.objects.create(
        user=user,
        name=name,
        token_hash=tokens.hash_token(secret),
        prefix=tokens.display_prefix(secret),
        scope=scope,
        expires_at=now + timedelta(days=expires_in_days),
    )
    audit.record(
        user,
        "token.created",
        token,
        f'Created access key "{name}" ({TokenScope(scope).label.lower()})',
        {"scope": scope, "expires_at": token.expires_at.isoformat()},
    )
    return IssuedToken(token=token, secret=secret)


@transaction.atomic
def revoke_token(token: AccessToken, actor: User) -> AccessToken:
    """Switch a token off for good. Revoking one that is already revoked changes nothing."""
    if token.user_id != actor.pk:
        raise DomainError("You can only revoke your own keys.", code="not_yours", status_code=403)
    token = AccessToken.objects.select_for_update().get(pk=token.pk)
    if token.revoked_at is None:
        token.revoked_at = timezone.now()
        token.save(update_fields=["revoked_at"])
        audit.record(
            actor,
            "token.revoked",
            token,
            f'Revoked access key "{token.name}" ({TokenScope(token.scope).label.lower()})',
            {"scope": token.scope},
        )
    return token


@sensitive_variables()
def authenticate_bearer(raw: str | None) -> tuple[AccessToken, User] | None:
    """The token and its owner for a raw token string, or None.

    None for anything that is not a usable token: unknown, malformed, revoked, expired, or owned by
    someone who has been deactivated. The caller answers 401 for all of them alike, so nobody can
    tell which it was. The token is found by its hash, never by comparing secrets.
    """
    if not tokens.has_token_format(raw):
        return None
    token = (
        AccessToken.objects.select_related("user__role")
        .filter(token_hash=tokens.hash_token(raw))
        .first()
    )
    now = timezone.now()
    if token is None or token.status_at(now) != "active" or not token.user.is_active:
        return None
    _touch_last_used(token, now)
    return token, token.user


def _touch_last_used(token: AccessToken, now) -> None:
    """Record that the token was used, at most once per `LAST_USED_RESOLUTION`.

    The write is made when the surrounding transaction commits (at once if there is none), not
    where it is asked for. Requests run in a transaction (`ATOMIC_REQUESTS`), and an `UPDATE` takes
    the row's lock until that transaction ends, which would be after the tool call itself: parallel
    calls from one assistant would queue behind the first, and revoking the key would wait for it.
    Written after the commit, the lock is held for a moment. The cost is that a request that is
    rolled back (an internal error) leaves no mark, which is right: it did not complete.

    The hook runs before the response is sent, so it must not wait either (`_write_last_used`)."""
    last = token.last_used_at
    if last is not None and now - last < LAST_USED_RESOLUTION:
        return
    # `robust`: a failure to note the time must never turn an answered request into an error.
    transaction.on_commit(lambda: _write_last_used(token, now), robust=True)


def _write_last_used(token: AccessToken, now) -> None:
    """Set `last_used_at`, if it is stale and nobody else has the key's row.

    Run from the commit hook, in autocommit, so it holds the row for this one statement. But the
    hook runs before the response is sent, and the owner revoking the key holds the same row
    (`revoke_token` locks it) until their own request commits: a plain `UPDATE` queued behind
    them and the assistant's reply waited too. "Last used" is a display field, so a locked row is
    skipped (`SKIP LOCKED`) and the next call writes it. Two calls arriving together still write
    once: the first takes the row, the second skips it or finds it fresh."""
    cutoff = now - LAST_USED_RESOLUTION
    stale = Q(last_used_at__isnull=True) | Q(last_used_at__lte=cutoff)
    with transaction.atomic():
        free_and_stale = (
            AccessToken.objects.select_for_update(skip_locked=True)
            .filter(stale, pk=token.pk)
            .values_list("pk", flat=True)
        )
        if not list(free_and_stale):
            return
        AccessToken.objects.filter(pk=token.pk).update(last_used_at=now)
    token.last_used_at = now
