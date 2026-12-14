"""Scheduled housekeeping for the email outbox (run by the worker, see `jobs.py`)."""

import logging
from datetime import datetime, timedelta

from apps.core.housekeeping import delete_in_batches

from .jobs import job
from .models import EmailMessage

logger = logging.getLogger(__name__)

# How long finished mail is kept. A message holds the whole email as it was sent (names, addresses
# and whatever a person typed into a note or a reason), so it is not kept for ever; but it is kept
# long enough to look into a complaint.
#
# Delivered mail (sent, or cancelled before it was) is kept for 120 days. That is longer than the
# longest reminder window an administrator can set (the storage reminder, at most 90 days), on
# purpose: a scheduled reminder is stopped from going out twice by the `dedupe_key` of the message
# that already went, so that message must outlive the time in which the reminder could be
# considered again.
DELIVERED_RETENTION = timedelta(days=120)
# Mail that could not be delivered after every try is kept longer, because it is the evidence when
# someone asks why they never heard.
FAILED_RETENTION = timedelta(days=180)


@job("housekeeping-email", every=timedelta(days=1))
def delete_old_email(now: datetime) -> None:
    """Remove finished mail from the outbox once its retention has passed.

    A message that is still `pending` is never touched, however old: it is waiting to be sent (or
    to be tried again). Age is counted from when the message was queued."""
    delivered = delete_in_batches(
        EmailMessage.objects.filter(
            status__in=[EmailMessage.Status.SENT, EmailMessage.Status.CANCELLED],
            created_at__lt=now - DELIVERED_RETENTION,
        )
    )
    failed = delete_in_batches(
        EmailMessage.objects.filter(
            status=EmailMessage.Status.FAILED, created_at__lt=now - FAILED_RETENTION
        )
    )
    if delivered or failed:
        logger.info("Housekeeping removed %s delivered and %s failed emails", delivered, failed)
