"""The background worker: runs due scheduled jobs and delivers queued email.

    python manage.py run_worker          # loop forever (what the Compose `worker` service runs)
    python manage.py run_worker --once   # one pass, then exit (a Cloud Run job, cron, tests)

A pass runs the due scheduled jobs, then delivers the due email (at most 50 messages). Both steps
are always attempted: a broken job does not stop the mail going out.

Exit status of `--once`: 0 when the pass ran to the end, or was cut short by SIGTERM / SIGINT
after the job or message in hand. 1 when a scheduled job raised, or the delivery step raised (a
database error, or a transport that crashed instead of reporting a `TransportError`), so that a
Cloud Run job execution shows as failed. A mail server refusing a message is not one of those: it is
recorded on the message, retried with a growing delay and, after six attempts, left as `failed` in
the outbox (logged at ERROR). The loop mode logs a failed pass and carries on with the next.

Passes may overlap (see `apps.notifications.jobs` and `service.deliver_one`): neither a scheduled
job nor an email is ever taken by two passes at once.
"""

import logging
import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, close_old_connections

from apps.notifications import trigger
from apps.notifications.jobs import run_due_jobs
from apps.notifications.service import deliver_pending
from apps.telegram.outbox import deliver_pending as deliver_telegram

logger = logging.getLogger(__name__)

_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


class Command(BaseCommand):
    help = "Run scheduled jobs and deliver queued emails."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Do a single pass and exit.")

    def handle(self, *args, once: bool = False, **options):
        stop = threading.Event()
        # Mail this process queues (reminders) is delivered by the pass that queued it: it must not
        # start another worker job to do what it is about to do itself.
        was_enabled = trigger.disable()
        # SIGTERM is how Cloud Run, Compose and Kubernetes ask for a shutdown, with about ten
        # seconds' grace before SIGKILL. The pass finishes the job or message it is in the middle
        # of (each is its own transaction) and starts no more. The previous handlers come back
        # afterwards so that running the command in-process (the tests) leaves none of this behind.
        previous = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in _STOP_SIGNALS}
        try:
            logger.info("Worker started (poll every %ss).", settings.WORKER_POLL_SECONDS)
            while not stop.is_set():
                try:
                    if not once:  # a long-lived loop must drop connections the server has closed
                        close_old_connections()
                    problems = self._pass(stop)
                except Exception:  # `_pass` guards its own steps; this is for anything around them
                    logger.exception("Worker pass failed")
                    problems = ["the worker pass crashed"]
                if once:
                    if problems:
                        raise CommandError("The worker pass failed: " + "; ".join(problems) + ".")
                    break
                stop.wait(settings.WORKER_POLL_SECONDS)
            logger.info("Worker stopped.")
        finally:
            trigger.restore(was_enabled)
            for sig, handler in previous.items():
                if handler is not None:  # None: a handler that was not installed from Python
                    signal.signal(sig, handler)

    def _pass(self, stop: threading.Event) -> list[str]:
        """One pass. Returns what went wrong, empty when nothing did."""
        problems: list[str] = []
        ran: list[str] = []
        sent = 0
        try:
            report = run_due_jobs(should_stop=stop.is_set)
        except Exception as exc:  # e.g. the database is unreachable
            logger.exception("Scheduled jobs failed")
            problems.append("the scheduled jobs could not be run")
            if isinstance(exc, DatabaseError):
                close_old_connections()  # a lost connection must not fail the delivery step too
        else:
            ran = report.ran
            if report.failed:
                problems.append("scheduled job(s) failed: " + ", ".join(report.failed))
        try:
            sent = deliver_pending(should_stop=stop.is_set)
        except Exception:
            logger.exception("Email delivery failed")
            problems.append("email delivery failed")
        telegram_sent = 0
        try:
            telegram_sent = deliver_telegram(should_stop=stop.is_set)
        except Exception:
            logger.exception("Telegram delivery failed")
            problems.append("Telegram delivery failed")
        if ran or sent or telegram_sent:
            logger.info("Worker pass: jobs=%s emails=%s telegram=%s", ran, sent, telegram_sent)
        return problems
