"""A tiny scheduler for recurring work (reminders, the weekly digest).

Apps register jobs with `@job("name", every=timedelta(...))` in a `jobs.py` module that their
AppConfig.ready() imports. The `run_worker` command calls `run_due_jobs()` on every poll; a job
runs when `every` has passed since its last run (stored in the database, so restarts are safe).

Jobs must be idempotent: they may run late, twice, or after a crash. Use the `dedupe_key`
argument of `service.send()` so a reminder is never queued twice.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from .models import JobRun

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    name: str
    func: Callable[[datetime], None]
    every: timedelta


REGISTRY: dict[str, Job] = {}


def job(name: str, *, every: timedelta):
    def decorator(func: Callable[[datetime], None]):
        REGISTRY[name] = Job(name, func, every)
        return func

    return decorator


def run_due_jobs(now: datetime | None = None) -> list[str]:
    """Run every job that is due. Returns the names that ran. A failing job is logged and
    retried on its next interval rather than blocking the others."""
    now = now or timezone.now()
    ran: list[str] = []
    for definition in list(REGISTRY.values()):
        with transaction.atomic():
            run, _ = JobRun.objects.select_for_update().get_or_create(
                name=definition.name, defaults={"last_run_at": now - definition.every}
            )
            if now - run.last_run_at < definition.every:
                continue
            try:
                with transaction.atomic():  # a job's partial work rolls back if it fails
                    definition.func(now)
            except Exception:
                logger.exception("Scheduled job %s failed", definition.name)
            run.last_run_at = now
            run.save(update_fields=["last_run_at"])
            ran.append(definition.name)
    return ran
