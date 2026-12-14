"""Scheduled housekeeping for the request-limit counters (run by the worker, see
apps.notifications.jobs)."""

import logging
from datetime import datetime, timedelta

from apps.core.housekeeping import delete_in_batches
from apps.notifications.jobs import job

from .models import RateCounter
from .ratelimit import WINDOW_SECONDS

logger = logging.getLogger(__name__)

# A counter that has not been touched for a day belongs to a window that ended long ago and to
# somebody who is not calling. (A counter is one row per limit that is moved to a new window in
# place, so the table is never larger than the number of people who ever called; this only tidies
# away the people who stopped.)
STALE_AFTER = timedelta(days=1)


@job("housekeeping-rate-limits", every=timedelta(days=1))
def delete_stale_counters(now: datetime) -> None:
    """Remove request-limit counters whose window ended over a day ago. A person who calls again
    simply gets a new row, so nothing is lost."""
    oldest_window = int((now - STALE_AFTER).timestamp() // WINDOW_SECONDS)
    deleted = delete_in_batches(RateCounter.objects.filter(bucket__lt=oldest_window))
    if deleted:
        logger.info("Housekeeping removed %s stale request-limit counters", deleted)
