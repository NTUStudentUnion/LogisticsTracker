"""Who may sign in. Invite-only: a Microsoft account is accepted only if an administrator has
already registered its email (or it was bound to an invited user before)."""

from dataclasses import dataclass
from enum import StrEnum

from django.db import transaction

from apps import audit

from .models import User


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
