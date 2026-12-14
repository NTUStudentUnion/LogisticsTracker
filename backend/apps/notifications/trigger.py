"""Starts the worker job at once when email is queued (Cloud Run only).

On Cloud Run the worker is a job, not a process that runs for ever. Cloud Scheduler starts it every
few minutes as a safety net (retries, hourly reminders, the weekly digest), but new mail would then
wait that long. So after a transaction that queued mail commits, the web service asks Cloud Run to
run the worker job now (`jobs.run` of the Cloud Run Admin API), and the job sends the mail a few
seconds later while the person who caused it carries on.

It is an optimisation and can never be a requirement:

* It is off unless `WORKER_TRIGGER_JOB` names the job (Terraform sets it when `worker_on_demand`
  is true), so development, Compose and the tests never call out.
* It runs only after the commit (`transaction.on_commit`): the job must find the rows, and a
  request that is rolled back queues nothing and so starts nothing.
* It never raises. If the call fails the mail stays in the outbox and the scheduled pass sends it.
* It is called synchronously, with a short timeout, because Cloud Run gives a request CPU only
  while it is being served: a background thread could be frozen before it had made the call.
* It is throttled per process: a burst of requests starts one pass, not one per request. Passes
  may overlap anyway (`apps.notifications.service.deliver_one`), so the throttle only saves effort.
  After a failure it waits longer, so an API that is down costs a request a couple of seconds only
  once in a minute, not on every request.
* The worker itself never calls it (`disable()`): its own reminders are delivered by the same pass.
"""

import logging
import threading
import time
from functools import lru_cache

from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)

RUN_URL = "https://run.googleapis.com/v2/{job}:run"
SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
TIMEOUT_SECONDS = 2
# Seconds before another start is asked for, after one that worked and after one that did not.
PAUSE_AFTER_START = 10
PAUSE_AFTER_FAILURE = 60


class _Throttle:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._not_before = 0.0
        self.enabled = True

    def allow(self) -> bool:
        """True for the caller that may make the call now; later callers wait their turn."""
        now = _now()
        with self._lock:
            if now < self._not_before:
                return False
            self._not_before = now + PAUSE_AFTER_START
            return True

    def failed(self) -> None:
        with self._lock:
            self._not_before = _now() + PAUSE_AFTER_FAILURE

    def reset(self) -> None:
        with self._lock:
            self._not_before = 0.0
            self.enabled = True


_throttle = _Throttle()


def _now() -> float:
    return time.monotonic()


def disable() -> bool:
    """Never start a worker from this process (the worker is the one process that must not).
    Returns whether it was enabled, so a caller that only borrows the process can put it back."""
    previous = _throttle.enabled
    _throttle.enabled = False
    return previous


def restore(enabled: bool) -> None:
    _throttle.enabled = enabled


def start_worker_after_commit() -> None:
    """Call after queueing mail. Starts the worker job once the transaction has committed."""
    if not settings.WORKER_TRIGGER_JOB or not _throttle.enabled:
        return
    transaction.on_commit(_start_worker, robust=True)


@lru_cache(maxsize=1)
def _session():
    # Imported here so that an install without Google's libraries only fails when this is used.
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _project = google.auth.default(scopes=SCOPES)
    return AuthorizedSession(credentials)


def _start_worker() -> None:
    if not _throttle.allow():
        return
    job = settings.WORKER_TRIGGER_JOB
    try:
        response = _session().post(RUN_URL.format(job=job), json={}, timeout=TIMEOUT_SECONDS)
    except Exception as exc:  # whatever went wrong, the scheduled pass sends the mail
        _throttle.failed()
        logger.warning(
            "Could not start the worker job (%s: %s); the scheduled pass will send the mail.",
            type(exc).__name__,
            exc,
        )
        return
    if response.status_code != 200:
        _throttle.failed()
        logger.warning(
            "Starting the worker job answered %s: %s. The scheduled pass will send the mail.",
            response.status_code,
            response.text[:300],
        )
