"""A tiny scheduler for recurring work (reminders, the weekly digest).

Apps register jobs with `@job("name", every=timedelta(...))` in a `jobs.py` module that their
AppConfig.ready() imports. The `run_worker` command calls `run_due_jobs()` on every pass; a job
runs when `every` has passed since its last run (stored in the database, so restarts are safe).

Passes may overlap: Cloud Scheduler starts a Cloud Run job every minute whether or not the last one
has finished, and a Cloud Run task that fails is retried. Each job's `JobRun` row is therefore the
lock for that job. A pass takes it with `SELECT ... FOR UPDATE SKIP LOCKED`, keeps it for the whole
run and writes the new `last_run_at` before it lets go, so of two passes that find a job due exactly
one runs it, and the other goes on to the next job instead of waiting (a pass that waited would hold
a database connection for as long as the other's job takes). A pass that starts later sees the new
`last_run_at` and finds the job not due.

Jobs must still be idempotent: they may run late, twice, or after a crash. Use the `dedupe_key`
argument of `service.send()` so a reminder is never queued twice (it is unique in the database, so
this holds even if two jobs did run together).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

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


@dataclass
class JobsReport:
    """What one call to `run_due_jobs` did, by job name. A job that was not due is in none of the
    lists."""

    ran: list[str] = field(default_factory=list)  # ran to the end
    failed: list[str] = field(default_factory=list)  # raised, so its work was rolled back
    busy: list[str] = field(default_factory=list)  # another pass held its row: left to that pass


Outcome = Literal["ran", "failed", "busy"]


def run_due_jobs(
    now: datetime | None = None, *, should_stop: Callable[[], bool] | None = None
) -> JobsReport:
    """Run every job that is due and not already being run by another pass.

    A failing job is logged, rolled back and listed in `failed`; it does not block the others, and
    like a job that succeeded it is next tried when its interval has passed again. `should_stop`
    is asked before each job, so a worker told to shut down finishes the job it is in and starts no
    other.
    """
    now = now or timezone.now()
    report = JobsReport()
    for definition in list(REGISTRY.values()):
        if should_stop is not None and should_stop():
            break
        outcome = _run_if_due(definition, now)
        if outcome is not None:
            getattr(report, outcome).append(definition.name)
    return report


def _run_if_due(definition: Job, now: datetime) -> Outcome | None:
    """Run one job under its row lock. Returns what happened, or None when it was not due."""
    # Make sure the row exists *before* locking it. `get_or_create` is its own transaction here,
    # so two passes creating it at once settle on one row (the loser's insert fails the unique
    # name and Django fetches the winner's), and neither holds the lock while it does.
    JobRun.objects.get_or_create(
        name=definition.name, defaults={"last_run_at": now - definition.every}
    )
    with transaction.atomic():
        locked = JobRun.objects.select_for_update(skip_locked=True)
        run = locked.filter(name=definition.name).first()
        if run is None:
            return "busy"
        if now - run.last_run_at < definition.every:
            return None
        try:
            with transaction.atomic():  # a job's partial work rolls back if it fails
                definition.func(now)
        except Exception:
            logger.exception("Scheduled job %s failed", definition.name)
            outcome = "failed"
        else:
            outcome = "ran"
        run.last_run_at = now
        run.save(update_fields=["last_run_at"])
        return outcome
