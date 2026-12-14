"""Deleting old rows in small, bounded steps (used by the scheduled housekeeping jobs).

A housekeeping job runs inside the scheduler's transaction (see `apps.notifications.jobs`), on a
database that may be a small Cloud SQL instance, so it must never turn into one huge `DELETE`. This
helper deletes in batches of `BATCH_SIZE` rows and stops after `MAX_BATCHES` of them; whatever is
left goes at the next run, which is how a first run over a big backlog is spread out instead of
being done at once. Running it again after a crash is harmless: it only ever removes rows that
match the filter it is given.
"""

import logging

from django.db.models import QuerySet

logger = logging.getLogger(__name__)

BATCH_SIZE = 1000
MAX_BATCHES = 20  # so at most 20,000 rows of one kind in one run


def delete_in_batches(
    queryset: QuerySet, *, batch_size: int = BATCH_SIZE, max_batches: int = MAX_BATCHES
) -> int:
    """Delete the rows of `queryset` a batch at a time and return how many went.

    The filter is applied again to each batch's primary keys when deleting, so a row that stopped
    matching between choosing it and deleting it (a session that was extended, say) stays."""
    total = 0
    for _ in range(max_batches):
        keys = list(queryset.order_by("pk").values_list("pk", flat=True)[:batch_size])
        if not keys:
            return total
        _deleted, per_model = queryset.filter(pk__in=keys).delete()
        total += per_model.get(queryset.model._meta.label, 0)
        if len(keys) < batch_size:
            return total
    logger.info(
        "Housekeeping stopped after %s %s rows; the rest goes at the next run",
        total,
        queryset.model._meta.label,
    )
    return total
