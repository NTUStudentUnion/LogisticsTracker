"""The background worker: runs due scheduled jobs and delivers queued email.

python manage.py run_worker          # loop forever (this is what the `worker` container runs)
python manage.py run_worker --once   # one pass, then exit (cron-style use, tests)
"""

import logging
import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.notifications.jobs import run_due_jobs
from apps.notifications.service import deliver_pending

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run scheduled jobs and deliver queued emails."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Do a single pass and exit.")

    def handle(self, *args, once: bool = False, **options):
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())

        logger.info("Worker started (poll every %ss).", settings.WORKER_POLL_SECONDS)
        while not stop.is_set():
            try:
                if not once:  # a long-lived loop must drop connections the server has closed
                    close_old_connections()
                ran = run_due_jobs().ran
                sent = deliver_pending()
                if ran or sent:
                    logger.info("Worker pass: jobs=%s emails=%s", ran, sent)
            except Exception:  # keep the loop alive; the next pass retries
                logger.exception("Worker pass failed")
            if once:
                break
            stop.wait(settings.WORKER_POLL_SECONDS)
        logger.info("Worker stopped.")
