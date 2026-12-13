import os
import signal
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.notifications import jobs, service
from apps.notifications.management.commands import run_worker
from apps.notifications.models import EmailMessage, JobRun
from apps.notifications.service import recipients_for, send
from apps.notifications.transports import TransportError

from .test_service import CONTENT

BACKEND = Path(__file__).resolve().parents[3]


def queue_mail(*addresses):
    for address in addresses:
        send(None, recipients_for(address), CONTENT, event="x")


@pytest.mark.django_db
def test_a_job_runs_when_due_and_then_waits_for_its_interval(registry):
    calls = []
    jobs.job("tick", every=timedelta(hours=1))(lambda now: calls.append(now))

    start = timezone.now()
    assert jobs.run_due_jobs(start).ran == ["tick"]  # first ever run is immediate
    assert jobs.run_due_jobs(start + timedelta(minutes=30)) == jobs.JobsReport()  # not due
    assert jobs.run_due_jobs(start + timedelta(hours=1)).ran == ["tick"]
    assert len(calls) == 2
    assert JobRun.objects.get(name="tick").last_run_at == start + timedelta(hours=1)


@pytest.mark.django_db
def test_a_failing_job_is_isolated_rolled_back_and_retried_next_interval(registry, caplog):
    def broken(now):
        send(None, recipients_for("x@example.org"), CONTENT, event="x")
        raise RuntimeError("bang")

    ok = []
    jobs.job("broken", every=timedelta(hours=1))(broken)
    jobs.job("fine", every=timedelta(hours=1))(lambda now: ok.append(1))

    start = timezone.now()
    report = jobs.run_due_jobs(start)
    assert (report.ran, report.failed) == (["fine"], ["broken"])
    assert ok == [1]
    assert EmailMessage.objects.count() == 0  # the broken job's partial work was rolled back
    assert "Scheduled job broken failed" in caplog.text
    # It counts as having had its turn: it is not retried on every pass, only at its interval.
    assert jobs.run_due_jobs(start + timedelta(minutes=1)) == jobs.JobsReport()
    assert jobs.run_due_jobs(start + timedelta(hours=1)).failed == ["broken"]


@pytest.mark.django_db
def test_jobs_stop_being_started_once_the_worker_is_told_to_stop(registry):
    ran = []
    jobs.job("first", every=timedelta(hours=1))(lambda now: ran.append("first"))
    jobs.job("second", every=timedelta(hours=1))(lambda now: ran.append("second"))

    report = jobs.run_due_jobs(should_stop=lambda: bool(ran))  # stop after the first has run
    assert report.ran == ["first"] and ran == ["first"]
    assert jobs.run_due_jobs().ran == ["second"]  # nothing was marked done that did not run


# --- run_worker --once ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_run_worker_once_runs_jobs_then_delivers_mail(registry, settings, monkeypatch):
    settings.EMAIL_TRANSPORT = "console"
    jobs.job("queue-mail", every=timedelta(hours=1))(lambda now: queue_mail("x@example.org"))
    call_command("run_worker", "--once")
    assert EmailMessage.objects.get().status == EmailMessage.Status.SENT


@pytest.mark.django_db
def test_run_worker_once_fails_when_a_job_raised_but_still_delivers_the_mail(registry):
    def broken(now):
        raise RuntimeError("bang")

    jobs.job("broken", every=timedelta(hours=1))(broken)
    queue_mail("x@example.org")
    with pytest.raises(CommandError, match=r"scheduled job.*broken"):
        call_command("run_worker", "--once")
    assert EmailMessage.objects.get().status == EmailMessage.Status.SENT


@pytest.mark.django_db
def test_run_worker_once_fails_when_the_delivery_step_raises_but_the_jobs_still_ran(
    registry, monkeypatch
):
    ran = []
    jobs.job("fine", every=timedelta(hours=1))(lambda now: ran.append(1))

    def broken(**kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(run_worker, "deliver_pending", broken)
    with pytest.raises(CommandError, match="email delivery failed"):
        call_command("run_worker", "--once")
    assert ran == [1]


@pytest.mark.django_db
def test_run_worker_once_fails_when_the_scheduler_raises_but_the_mail_still_goes(
    registry, monkeypatch
):
    def broken(**kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(run_worker, "run_due_jobs", broken)
    queue_mail("x@example.org")
    with pytest.raises(CommandError, match="could not be run"):
        call_command("run_worker", "--once")
    assert EmailMessage.objects.get().status == EmailMessage.Status.SENT


@pytest.mark.django_db
def test_run_worker_once_succeeds_when_a_mail_server_refuses_a_message(registry, monkeypatch):
    """A refusal is the outbox's business (attempts, backoff, `failed`), not a failed pass."""

    class Refusing:
        def send(self, message):
            raise TransportError("550 mailbox unavailable")

    monkeypatch.setattr(service, "get_transport", lambda: Refusing())
    queue_mail("x@example.org")
    call_command("run_worker", "--once")  # no exception: exit status 0
    row = EmailMessage.objects.get()
    assert row.status == EmailMessage.Status.PENDING and row.attempts == 1
    assert "550" in row.last_error


@pytest.mark.django_db
def test_a_transport_that_crashes_fails_the_pass_without_holding_up_the_other_mail(
    registry, monkeypatch, caplog
):
    sent = []

    class Crashing:
        def send(self, message):
            if message.to_email == "poison@example.org":
                raise ValueError("not a TransportError")
            sent.append(message.to_email)

    monkeypatch.setattr(service, "get_transport", lambda: Crashing())
    queue_mail("poison@example.org", "a@example.org", "b@example.org")
    with pytest.raises(CommandError, match="email delivery failed"):
        call_command("run_worker", "--once")

    assert sorted(sent) == ["a@example.org", "b@example.org"]  # the pass carried on
    poison = EmailMessage.objects.get(to_email="poison@example.org")
    assert poison.status == EmailMessage.Status.PENDING and poison.attempts == 1  # and backs off
    assert "Unexpected ValueError: not a TransportError" in poison.last_error
    assert "The email transport crashed" in caplog.text
    call_command("run_worker", "--once")  # next pass: the poisoned message waits, nothing fails


@pytest.mark.django_db
def test_run_worker_stops_after_the_message_in_hand_when_told_to_shut_down(registry, monkeypatch):
    sent = []

    class Terminated:
        def send(self, message):
            sent.append(message.to_email)
            signal.raise_signal(signal.SIGTERM)  # what Cloud Run does, ten seconds before SIGKILL

    monkeypatch.setattr(service, "get_transport", lambda: Terminated())
    queue_mail("a@example.org", "b@example.org", "c@example.org")
    before = signal.getsignal(signal.SIGTERM)
    call_command("run_worker", "--once")  # a clean stop is not a failure: no exception

    assert len(sent) == 1
    assert EmailMessage.objects.filter(status=EmailMessage.Status.SENT).count() == 1
    assert EmailMessage.objects.filter(status=EmailMessage.Status.PENDING).count() == 2
    assert signal.getsignal(signal.SIGTERM) is before  # the command's handler is gone again


def test_run_worker_once_exits_with_status_1_when_the_database_cannot_be_reached():
    """The real exit status, from the real command line (`call_command` only raises)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DB_")}
    env["DATABASE_URL"] = "postgres://nobody:nothing@127.0.0.1:1/none"  # nothing listens on port 1
    result = subprocess.run(
        [sys.executable, "manage.py", "run_worker", "--once"],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 1, result.stderr
    assert "CommandError: The worker pass failed" in result.stderr
