"""Queueing and delivering Telegram messages, the way `apps.notifications.service` does email.

Domain code never talks to Telegram. It calls `queue(...)` inside its own transaction, which
writes an outbox row; the worker calls `deliver_pending()`. A row is claimed with `FOR UPDATE SKIP
LOCKED` and its outcome committed with it, so passes that overlap never send one message twice and
never wait for each other. Delivery is at-least-once, as email's is: a process killed after
Telegram accepted a message but before the commit sends it again.
"""

import logging
from collections.abc import Callable
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.notifications import trigger

from . import botapi
from .models import TelegramAccount, TelegramMessage
from .util import clip_html

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 6
# Telegram refuses a message over 4096 characters of text; a notification is far shorter, but a
# long note must never turn a delivery into a permanent failure.
MAX_TEXT = 4000
# The longest wait Telegram's own "retry after" is allowed to impose on one message.
MAX_RETRY_AFTER = 300
# How long a message waits after Telegram refused the bot token, without spending an attempt.
TOKEN_RETRY = timedelta(minutes=5)


def queue(
    chat_id: int,
    text: str,
    *,
    event: str,
    user=None,
    category: str = "",
    buttons: list[list[dict[str, str]]] | None = None,
    related: tuple[str, int] | None = None,
    dedupe_key: str | None = None,
) -> TelegramMessage | None:
    """Queue `text` (Telegram HTML) for `chat_id`. Nothing is queued while the bot is switched off.
    With a `dedupe_key` a second call with the same key does nothing, which is what makes scheduled
    reminders safe to run again. Returns the row, or None when nothing was queued."""
    if not settings.TELEGRAM_ENABLED:
        return None
    if dedupe_key and TelegramMessage.objects.filter(dedupe_key=dedupe_key).exists():
        return None
    message = TelegramMessage.objects.create(
        user=user if getattr(user, "pk", None) else None,
        chat_id=chat_id,
        category=category,
        event=event,
        text=clip_html(text, MAX_TEXT),
        buttons=buttons or [],
        related_type=related[0] if related else "",
        related_id=related[1] if related else None,
        dedupe_key=dedupe_key,
    )
    trigger.start_worker_after_commit()
    return message


# The events that arrive without the sound or the buzz: the reminders before something is due,
# the removal reminders and the weekly digest, which are not urgent. An overdue loan, a request, a
# decision and a stock alert still make a sound. A silent message stays in the chat to read later.
QUIET_EVENTS = frozenset(
    {"loan.due_soon", "loan.due_today", "storage.removal_reminder", "ops.digest"}
)


# --- Delivery (called by the worker) -------------------------------------------------------------
class DeliveryError(Exception):
    """Something other than Telegram saying no went wrong: a bug or a broken setup. It is recorded
    on the message like any failed attempt, so it cannot hold up the ones behind it; this is raised
    afterwards so the worker's pass shows as failed."""


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(60, 2**attempts))


def _fail(message: TelegramMessage, error: str, *, final: bool = False) -> None:
    message.attempts += 1
    message.last_error = error[:2000]
    if final or message.attempts >= MAX_ATTEMPTS:
        message.status = TelegramMessage.Status.FAILED
        logger.error(
            "Telegram message %s failed for good after %s attempts: %s",
            message.pk,
            message.attempts,
            error,
        )
    else:
        message.next_attempt_at = timezone.now() + _backoff(message.attempts)
        logger.warning(
            "Telegram message %s failed (attempt %s): %s", message.pk, message.attempts, error
        )


def _refused(message: TelegramMessage, refusal: botapi.TelegramRefused) -> None:
    text = refusal.description.lower()
    if refusal.code == 429:
        wait = min(refusal.retry_after or 30, MAX_RETRY_AFTER)
        message.attempts += 1
        message.last_error = str(refusal)[:2000]
        message.next_attempt_at = timezone.now() + timedelta(seconds=wait)
        if message.attempts >= MAX_ATTEMPTS * 2:
            # Rate limiting is Telegram's pacing, not the message's fault, so it gets twice the
            # attempts; when even those run out the message is lost, and the log must say so (as
            # `_fail` does for every other way of failing for good). Ids and counts only.
            message.status = TelegramMessage.Status.FAILED
            logger.error(
                "Telegram message %s failed for good after %s attempts: "
                "gave up because Telegram kept rate limiting it",
                message.pk,
                message.attempts,
            )
        return
    if refusal.code == 403 or (refusal.code == 400 and "chat not found" in text):
        # The person blocked the bot, deleted the chat, or never opened one (a login with the
        # `write` scope not granted): retrying cannot help, and the profile should say so.
        TelegramAccount.objects.filter(telegram_id=message.chat_id).update(can_message=False)
        _fail(message, str(refusal), final=True)
        return
    if refusal.code in (401, 404):
        # The token was revoked or is wrong: a setup problem the operator can fix, not the
        # message's fault. Like a missing token, it spends no attempt (six would be gone in about
        # an hour), the message waits a few minutes, and the pass stops: every other message would
        # be refused the same way.
        logger.error("Telegram refused the bot token (%s): check TELEGRAM_BOT_TOKEN", refusal.code)
        message.last_error = str(refusal)[:2000]
        message.next_attempt_at = timezone.now() + TOKEN_RETRY
        message.token_refused = True
        return
    if 400 <= refusal.code < 500:  # a message Telegram will never accept
        _fail(message, str(refusal), final=True)
        return
    _fail(message, str(refusal))  # Telegram's own trouble: try again later


def deliver_one() -> TelegramMessage | None:
    """Send the oldest due message. Returns it, or None when nothing is due. Raises `DeliveryError`,
    after recording the failed attempt, if the call crashed."""
    crashed: Exception | None = None
    with transaction.atomic():
        message = (
            TelegramMessage.objects.select_for_update(skip_locked=True)
            .filter(status=TelegramMessage.Status.PENDING, next_attempt_at__lte=timezone.now())
            .order_by("next_attempt_at", "id")
            .first()
        )
        if message is None:
            return None
        try:
            botapi.send_message(
                message.chat_id,
                message.text,
                message.buttons,
                silent=message.event in QUIET_EVENTS,
            )
        except botapi.TelegramRefused as refusal:
            _refused(message, refusal)
        except botapi.TelegramUnreachable as exc:
            _fail(message, f"Telegram could not be reached: {exc}")
        except Exception as exc:
            logger.exception("Sending Telegram message %s crashed", message.pk)
            _fail(message, f"Unexpected {type(exc).__name__}")
            crashed = exc
        else:
            message.status = TelegramMessage.Status.SENT
            message.sent_at = timezone.now()
            message.attempts += 1
            message.last_error = ""
            # A message got through, so the person can be reached again.
            TelegramAccount.objects.filter(telegram_id=message.chat_id, can_message=False).update(
                can_message=True
            )
        message.save()
    if crashed is not None:
        raise DeliveryError(f"Sending Telegram message {message.pk} crashed.") from crashed
    return message


def deliver_pending(limit: int = 25, *, should_stop: Callable[[], bool] | None = None) -> int:
    """Deliver up to `limit` due messages and return how many were handled. Does nothing while the
    bot is switched off (the messages wait). Raises `DeliveryError` at the end if any crashed."""
    if not settings.TELEGRAM_ENABLED:
        return 0
    if not botapi.configured():
        # Nothing can be sent, and trying would only use up each message's attempts: leave them
        # exactly as they are until the token is set, and say so (once a pass, only if any wait).
        waiting = TelegramMessage.objects.filter(
            status=TelegramMessage.Status.PENDING, next_attempt_at__lte=timezone.now()
        ).count()
        if waiting:
            logger.warning(
                "%s Telegram messages are waiting and TELEGRAM_BOT_TOKEN is not set", waiting
            )
        return 0
    processed = crashes = 0
    while processed < limit and not (should_stop is not None and should_stop()):
        try:
            message = deliver_one()
        except DeliveryError:
            crashes += 1
        else:
            if message is None:
                break
            if getattr(message, "token_refused", False):
                processed += 1
                break
        processed += 1
    if crashes:
        raise DeliveryError(f"{crashes} of {processed} Telegram messages hit an unexpected error.")
    return processed
