"""Scheduled housekeeping for Telegram (run by the worker, see apps.notifications.jobs)."""

import logging
from datetime import datetime, timedelta

from apps.core.housekeeping import delete_in_batches
from apps.notifications.housekeeping import DELIVERED_RETENTION, FAILED_RETENTION
from apps.notifications.jobs import job

from .models import Conversation, LinkChallenge, Pending, SeenUpdate, TelegramMessage

logger = logging.getLogger(__name__)

# Short-lived working rows are kept a day past their expiry, which is long enough for a problem to
# be looked into and short enough that nothing of a conversation lingers.
WORKING_ROWS_GRACE = timedelta(days=1)
# Telegram does not repeat an update for more than a day or so; two days of memory is plenty.
SEEN_UPDATES_KEPT = timedelta(days=2)


@job("housekeeping-telegram", every=timedelta(days=1))
def housekeeping(now: datetime) -> None:
    """Delete what Telegram no longer needs: delivered and cancelled messages after the same 120
    days as email (failed ones after 180: the evidence when someone says they never heard;
    **pending ones never**, however old), and expired codes, confirmations, conversations and
    update ids."""
    Status = TelegramMessage.Status
    deleted = {
        "sent or cancelled messages": delete_in_batches(
            TelegramMessage.objects.filter(
                status__in=[Status.SENT, Status.CANCELLED],
                created_at__lt=now - DELIVERED_RETENTION,
            )
        ),
        "failed messages": delete_in_batches(
            TelegramMessage.objects.filter(
                status=Status.FAILED, created_at__lt=now - FAILED_RETENTION
            )
        ),
        "link challenges": delete_in_batches(
            LinkChallenge.objects.filter(expires_at__lt=now - WORKING_ROWS_GRACE)
        ),
        "confirmations": delete_in_batches(
            Pending.objects.filter(expires_at__lt=now - WORKING_ROWS_GRACE)
        ),
        "conversations": delete_in_batches(
            Conversation.objects.filter(expires_at__lt=now - WORKING_ROWS_GRACE)
        ),
        "update ids": delete_in_batches(
            SeenUpdate.objects.filter(created_at__lt=now - SEEN_UPDATES_KEPT)
        ),
    }
    for what, count in deleted.items():
        if count:
            logger.info("Housekeeping removed %s Telegram %s", count, what)
