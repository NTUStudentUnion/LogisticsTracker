"""Scheduled housekeeping for the OAuth sign-in of assistants (run by the worker, see
apps.notifications.jobs)."""

import logging
from datetime import datetime, timedelta

from apps.core.housekeeping import delete_in_batches
from apps.notifications.jobs import job

from .models import AccessToken, OAuthCode

logger = logging.getLogger(__name__)

# A code lasts two minutes; it is kept for a day after that, as `oauth.py` already does when it
# makes a new one, so that a code presented again soon after it ran out is still recognised as a
# reuse (which ends the connection it made) rather than as an unknown code.
CODE_RETENTION = timedelta(days=1)
# The short-lived access tokens OAuth hands out (one an hour for each connected assistant) are of no
# use to anybody once they have expired.
OAUTH_TOKEN_RETENTION = timedelta(days=7)


@job("housekeeping-oauth", every=timedelta(days=1))
def delete_oauth_leftovers(now: datetime) -> None:
    """Remove authorisation codes and OAuth access tokens that ran out a while ago.

    Not touched, on purpose: personal access keys (`AccessToken` rows with no connection), revoked
    or not, and every `OAuthConnection`. Those are kept for the audit trail (what a person or an
    assistant did is traced to them through the audit log)."""
    codes = delete_in_batches(OAuthCode.objects.filter(expires_at__lt=now - CODE_RETENTION))
    access_tokens = delete_in_batches(
        AccessToken.objects.filter(
            connection__isnull=False, expires_at__lt=now - OAUTH_TOKEN_RETENTION
        )
    )
    if codes or access_tokens:
        logger.info(
            "Housekeeping removed %s authorisation codes and %s OAuth access tokens",
            codes,
            access_tokens,
        )
