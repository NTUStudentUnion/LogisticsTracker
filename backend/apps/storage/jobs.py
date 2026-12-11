"""Scheduled storage reminders (run by the worker, see apps.notifications.jobs)."""

from datetime import datetime, timedelta

from django.utils import timezone

from apps.core.models import SiteSettings
from apps.notifications.jobs import job

from . import emails
from .models import StorageDirection, StorageEntry, StorageStatus
from .stock import stored_qty


@job("storage-reminders", every=timedelta(hours=1))
def send_removal_reminders(now: datetime) -> None:
    """Remind a committee to collect items whose expected removal date is near or past.

    Only completed put-ins with a `remove_by` date are considered, and only while some of that
    item is still stored. As with loans, every email has a dedupe key, so the hourly runs and any
    catch-up after downtime never double-send:

        before the date   once per entry, when it first falls inside `storage_reminder_days`
        on the date       once
        after the date    once per `overdue_repeat_days` period
    """
    site = SiteSettings.load()
    local_now = timezone.localtime(now)
    if local_now.hour < site.reminder_hour:
        return
    today = local_now.date()
    window = today + timedelta(days=site.storage_reminder_days)

    entries = StorageEntry.objects.filter(
        status=StorageStatus.COMPLETED,
        direction=StorageDirection.PUT_IN,
        remove_by__isnull=False,
        remove_by__lte=window,
    ).select_related("committee", "location", "requested_by")

    for entry in entries:
        still_stored = stored_qty(entry.committee_id, entry.location_id, entry.name)
        if still_stored <= 0:
            continue
        days_left = (entry.remove_by - today).days
        if days_left < 0:
            period = (-days_left - 1) // site.overdue_repeat_days
            key = f"storage-removal:{entry.pk}:{entry.remove_by}:over{period}"
        elif days_left == 0:
            key = f"storage-removal:{entry.pk}:{entry.remove_by}:today"
        else:
            key = f"storage-removal:{entry.pk}:{entry.remove_by}:soon"
        emails.removal_due(entry, min(still_stored, entry.qty), days_left, dedupe_key=key)
