from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.notifications import jobs
from apps.notifications.models import EmailMessage, JobRun
from apps.notifications.service import recipients_for, send

from .test_service import CONTENT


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
def test_run_worker_once_runs_jobs_then_delivers_mail(registry, settings, monkeypatch):
    settings.EMAIL_TRANSPORT = "console"
    jobs.job("queue-mail", every=timedelta(hours=1))(
        lambda now: send(None, recipients_for("x@example.org"), CONTENT, event="x")
    )
    call_command("run_worker", "--once")
    assert EmailMessage.objects.get().status == EmailMessage.Status.SENT
