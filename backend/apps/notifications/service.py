"""Queueing and delivering email.

Domain code never talks to a mail server. It calls `send(...)` inside its own transaction, which
writes outbox rows (honouring each person's preferences); the worker calls `deliver_pending()`.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User

from .catalog import CATEGORIES, Category, category_for
from .content import EmailContent, render
from .models import EmailMessage, NotificationPreference
from .transports import TransportError, get_transport

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 6


@dataclass(frozen=True)
class Recipient:
    email: str
    name: str = ""
    user: User | None = None


# --- Preferences ---------------------------------------------------------------------------------
def categories_for(user: User) -> list[Category]:
    """Categories this user may see and switch: those without a required permission, or whose
    permission they hold."""
    return [
        c
        for c in CATEGORIES
        if not c.required_permission or user.has_permission(c.required_permission)
    ]


def preference_map(user: User) -> dict[str, bool]:
    """Effective on/off for every category the user can see."""
    explicit = dict(user.notification_preferences.values_list("category", "enabled"))
    return {c.key: explicit.get(c.key, c.default_enabled) for c in categories_for(user)}


def is_enabled(user: User, category: Category) -> bool:
    if category.required_permission and not user.has_permission(category.required_permission):
        return False
    pref = user.notification_preferences.filter(category=category.key).first()
    return pref.enabled if pref else category.default_enabled


@transaction.atomic
def set_preferences(user: User, choices: dict[str, bool]) -> dict[str, bool]:
    allowed = {c.key for c in categories_for(user)}
    unknown = set(choices) - allowed
    if unknown:
        raise ValueError(f"Unknown or unavailable categories: {', '.join(sorted(unknown))}")
    for key, enabled in choices.items():
        NotificationPreference.objects.update_or_create(
            user=user, category=key, defaults={"enabled": bool(enabled)}
        )
    return preference_map(user)


# --- Recipients ----------------------------------------------------------------------------------
def recipients_for(*people: User | str | None) -> list[Recipient]:
    """Turn users and/or bare email addresses into unique recipients (by email, case-insensitive).
    An email that belongs to a user is linked to that account so their preferences apply."""
    seen: dict[str, Recipient] = {}
    for person in people:
        if not person:
            continue
        if isinstance(person, User):
            user = person
        else:
            email = person.strip().lower()
            if not email or email in seen:
                continue
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if user is None:
                seen[email] = Recipient(email=email)
                continue
        if user.is_active and user.email not in seen:
            seen[user.email] = Recipient(email=user.email, name=user.display_name, user=user)
    return list(seen.values())


def ops_recipients() -> list[Recipient]:
    """Everyone who may receive operations emails; per-category opt-outs are applied in send()."""
    users = [
        u
        for u in User.objects.filter(is_active=True).select_related("role")
        if u.has_permission("notifications.ops")
    ]
    return recipients_for(*users)


# --- Sending -------------------------------------------------------------------------------------
def send(
    category: str | None,
    recipients: Iterable[Recipient],
    content: EmailContent,
    *,
    event: str,
    dedupe_key: str | None = None,
    related: tuple[str, int] | None = None,
) -> list[EmailMessage]:
    """Queue `content` for each recipient who has not opted out of `category`.

    `category=None` marks a transactional email that cannot be switched off. With a `dedupe_key`,
    sending the same key again (per recipient) is a no-op, which makes scheduled reminders safe to
    re-run. Returns only the rows actually created.
    """
    cat = category_for(category) if category else None
    created: list[EmailMessage] = []
    for recipient in recipients:
        if cat and recipient.user and not is_enabled(recipient.user, cat):
            continue
        key = f"{dedupe_key}|{recipient.email}" if dedupe_key else None
        if key and EmailMessage.objects.filter(dedupe_key=key).exists():
            continue
        text, html = render(content, category_key=category, to_user=recipient.user is not None)
        created.append(
            EmailMessage.objects.create(
                to_email=recipient.email,
                to_name=recipient.name,
                subject=content.subject,
                body_text=text,
                body_html=html,
                category=category or "",
                event=event,
                related_type=related[0] if related else "",
                related_id=related[1] if related else None,
                dedupe_key=key,
            )
        )
    return created


# --- Delivery (called by the worker) -------------------------------------------------------------
def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(60, 2**attempts))


def deliver_one() -> EmailMessage | None:
    """Send the oldest due message. Returns it, or None when nothing is due."""
    with transaction.atomic():
        message = (
            EmailMessage.objects.select_for_update(skip_locked=True)
            .filter(status=EmailMessage.Status.PENDING, next_attempt_at__lte=timezone.now())
            .order_by("next_attempt_at", "id")
            .first()
        )
        if message is None:
            return None
        try:
            get_transport().send(message)
        except TransportError as exc:
            message.attempts += 1
            message.last_error = str(exc)[:2000]
            if message.attempts >= MAX_ATTEMPTS:
                message.status = EmailMessage.Status.FAILED
            else:
                message.next_attempt_at = timezone.now() + _backoff(message.attempts)
            logger.warning("Email %s failed (attempt %s): %s", message.pk, message.attempts, exc)
        else:
            message.status = EmailMessage.Status.SENT
            message.sent_at = timezone.now()
            message.attempts += 1
            message.last_error = ""
        message.save()
        return message


def deliver_pending(limit: int = 50) -> int:
    """Deliver up to `limit` due messages. Returns how many were processed."""
    processed = 0
    while processed < limit and deliver_one() is not None:
        processed += 1
    return processed
