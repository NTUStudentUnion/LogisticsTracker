"""Scheduled housekeeping for rows that belong to no app of ours (run by the worker, see
apps.notifications.jobs)."""

import logging
from datetime import datetime, timedelta

from django.contrib.sessions.models import Session

from apps.notifications.jobs import job

from .housekeeping import delete_in_batches

logger = logging.getLogger(__name__)


@job("housekeeping-sessions", every=timedelta(days=1))
def delete_expired_sessions(now: datetime) -> None:
    """Remove sessions that have expired.

    Sessions are kept in the database, nothing else clears them, and every visit to the Microsoft
    sign-in address (signed in or not) writes one, so without this the table only grows. An expired
    session is already refused, so deleting it changes nothing for anybody."""
    deleted = delete_in_batches(Session.objects.filter(expire_date__lt=now))
    if deleted:
        logger.info("Housekeeping removed %s expired sessions", deleted)
