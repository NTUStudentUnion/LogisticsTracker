"""Queueing and delivering email.

Domain code never talks to a mail server. It calls `send(...)` inside its own transaction, which
writes outbox rows (honouring each person's preferences); the worker calls `deliver_pending()`.
"""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User

from . import trigger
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


def unavailable_categories(user: User, keys) -> list[str]:
    """The keys among `keys` that are not categories `user` may choose, sorted."""
    allowed = {c.key for c in categories_for(user)}
    return sorted(set(keys) - allowed)


def unavailable_categories_message(unknown: list[str]) -> str:
    return f"Unknown or unavailable categories: {', '.join(unknown)}"


@transaction.atomic
def set_preferences(user: User, choices: dict[str, bool]) -> dict[str, bool]:
    unknown = unavailable_categories(user, choices)
    if unknown:
        raise ValueError(unavailable_categories_message(unknown))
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
    """Everyone who may receive OSC emails; per-category opt-outs are applied in send()."""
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
    recipients = list(recipients)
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
    if category:
        # The same notification, as a summary, on Telegram for people who linked it (their own
        # choice, apart from email's). It never raises: the email above must stand either way.
        from apps.telegram import notify

        notify.mirror(
            category, recipients, content, event=event, dedupe_key=dedupe_key, related=related
        )
    if created:
        trigger.start_worker_after_commit()
    return created


# --- Delivery (called by the worker) -------------------------------------------------------------
class DeliveryError(Exception):
    """A transport raised something other than `TransportError`: a bug or a broken setup, not a mail
    server saying no. The message is recorded as a failed attempt like any other, so it cannot hold
    up the ones behind it; this is raised afterwards so the worker's pass is reported as failed."""


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(60, 2**attempts))


def _record_failure(message: EmailMessage, error: str) -> None:
    message.attempts += 1
    message.last_error = error[:2000]
    if message.attempts >= MAX_ATTEMPTS:
        message.status = EmailMessage.Status.FAILED
        logger.error(
            "Email %s failed for good after %s attempts: %s", message.pk, message.attempts, error
        )
    else:
        message.next_attempt_at = timezone.now() + _backoff(message.attempts)
        logger.warning("Email %s failed (attempt %s): %s", message.pk, message.attempts, error)


def deliver_one() -> EmailMessage | None:
    """Send the oldest due message. Returns it, or None when nothing is due.

    The row is claimed with `FOR UPDATE SKIP LOCKED` and stays locked until the outcome is
    committed, so passes that overlap never pick the same message: the later one takes the next due
    message, or finds none. The mail server is called while the lock is held, which makes delivery
    at-least-once: if the process is killed after the server accepted a message but before the
    commit, the row is still pending and is sent again. No design closes that window for an
    external side effect; a repeat is the safe side of it.

    Raises `DeliveryError`, after recording the failed attempt, if the transport crashed.
    """
    crashed: Exception | None = None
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
            _record_failure(message, str(exc))
        except Exception as exc:
            logger.exception("The email transport crashed sending email %s", message.pk)
            _record_failure(message, f"Unexpected {type(exc).__name__}: {exc}")
            crashed = exc
        else:
            message.status = EmailMessage.Status.SENT
            message.sent_at = timezone.now()
            message.attempts += 1
            message.last_error = ""
        message.save()
    if crashed is not None:
        raise DeliveryError(f"The email transport crashed sending email {message.pk}.") from crashed
    return message


def deliver_pending(limit: int = 50, *, should_stop: Callable[[], bool] | None = None) -> int:
    """Deliver up to `limit` due messages. Returns how many were processed.

    `should_stop` is asked before each message, so a worker told to shut down finishes the message
    it is on and starts no other. If any message hit an unexpected transport error the rest are
    still tried, and `DeliveryError` is raised at the end.
    """
    processed = crashes = 0
    while processed < limit and not (should_stop is not None and should_stop()):
        try:
            if deliver_one() is None:
                break
        except DeliveryError:
            crashes += 1  # already logged and recorded on the row
        processed += 1
    if crashes:
        raise DeliveryError(f"{crashes} of {processed} emails hit an unexpected sending error.")
    return processed
