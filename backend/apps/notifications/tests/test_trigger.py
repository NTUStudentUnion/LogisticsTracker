"""Starting the worker job when mail is queued (apps/notifications/trigger.py).

Nothing here reaches Google: the HTTP call is intercepted by `responses`, and the credentials are
a token that needs no refresh, so the request that is checked is the one `AuthorizedSession` would
really send."""

import json
import logging
from datetime import timedelta

import pytest
import requests
import responses
from django.core.management import call_command
from django.db import transaction
from google.oauth2.credentials import Credentials

from apps.notifications import jobs, trigger
from apps.notifications.models import EmailMessage
from apps.notifications.service import recipients_for, send

from .test_service import CONTENT

JOB = "projects/demo-project/locations/asia-southeast1/jobs/demo-worker"
RUN_URL = "https://run.googleapis.com/v2/" + JOB + ":run"


@pytest.fixture
def clock(monkeypatch):
    """A clock the test moves by hand, so the throttle can be crossed without waiting."""
    now = [1000.0]
    monkeypatch.setattr(trigger, "_now", lambda: now[0])
    return now


@pytest.fixture
def on(settings, clock, monkeypatch):
    """The trigger switched on, with a token that is valid without asking Google for one."""
    settings.WORKER_TRIGGER_JOB = JOB
    trigger._throttle.reset()
    trigger._session.cache_clear()
    monkeypatch.setattr(
        "google.auth.default", lambda scopes=None: (Credentials(token="the-token"), "demo-project")
    )
    yield
    trigger._throttle.reset()
    trigger._session.cache_clear()


def queue(address="ada@example.org"):
    return send(None, recipients_for(address), CONTENT, event="x")


@responses.activate
def test_it_is_off_unless_a_job_is_named(settings, django_capture_on_commit_callbacks, db):
    settings.WORKER_TRIGGER_JOB = ""
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        queue()
    assert callbacks == []
    assert len(responses.calls) == 0


@responses.activate
def test_queueing_mail_starts_the_worker_job_after_the_commit(
    on, django_capture_on_commit_callbacks, db
):
    responses.post(RUN_URL, json={"name": "operations/x"}, status=200)
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        queue()
    assert len(callbacks) == 1  # waiting for the commit...
    assert len(responses.calls) == 0  # ...and nothing sent before it

    callbacks[0]()  # the commit happened
    (call,) = responses.calls
    assert call.request.method == "POST"
    assert call.request.url == RUN_URL
    assert call.request.headers["Authorization"] == "Bearer the-token"
    assert json.loads(call.request.body) == {}
    assert EmailMessage.objects.count() == 1  # the rows were there for the job to find


@responses.activate
def test_a_request_that_rolls_back_starts_nothing(on, django_capture_on_commit_callbacks, db):
    responses.post(RUN_URL, status=200)
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        try:
            with transaction.atomic():
                queue()
                raise RuntimeError("the request failed")
        except RuntimeError:
            pass
    assert callbacks == []
    assert len(responses.calls) == 0
    assert EmailMessage.objects.count() == 0


@responses.activate
def test_nothing_is_started_when_no_mail_was_queued(on, django_capture_on_commit_callbacks, db):
    """A repeated reminder (same dedupe key) or an opted-out person queues nothing."""
    responses.post(RUN_URL, status=200)
    with django_capture_on_commit_callbacks(execute=True):
        send(None, recipients_for("ada@example.org"), CONTENT, event="x", dedupe_key="once")
    assert len(responses.calls) == 1

    trigger._throttle.reset()  # so that the throttle is not what stops the second one
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        send(None, recipients_for("ada@example.org"), CONTENT, event="x", dedupe_key="once")
    assert callbacks == []
    assert len(responses.calls) == 1


@responses.activate
def test_a_burst_starts_one_pass_and_a_later_request_starts_another(
    on, clock, django_capture_on_commit_callbacks, db
):
    responses.post(RUN_URL, status=200)
    with django_capture_on_commit_callbacks(execute=True):
        queue("a@example.org")
        queue("b@example.org")
        queue("c@example.org")
    assert len(responses.calls) == 1

    clock[0] += trigger.PAUSE_AFTER_START - 1
    with django_capture_on_commit_callbacks(execute=True):
        queue("d@example.org")
    assert len(responses.calls) == 1

    clock[0] += 2
    with django_capture_on_commit_callbacks(execute=True):
        queue("e@example.org")
    assert len(responses.calls) == 2


@responses.activate
def test_a_failed_call_never_reaches_the_request_and_is_not_repeated_at_once(
    on, clock, django_capture_on_commit_callbacks, db, caplog
):
    responses.post(RUN_URL, body=requests.ConnectionError("no route"))
    with (
        caplog.at_level(logging.WARNING, logger=trigger.logger.name),
        django_capture_on_commit_callbacks(execute=True),
    ):
        queue("a@example.org")  # must not raise
    assert "Could not start the worker job" in caplog.text
    assert "ConnectionError" in caplog.text
    assert EmailMessage.objects.count() == 1  # the mail is still queued for the scheduled pass

    clock[0] += trigger.PAUSE_AFTER_START + 1  # past the normal pause, inside the failure pause
    with django_capture_on_commit_callbacks(execute=True):
        queue("b@example.org")
    assert len(responses.calls) == 1

    clock[0] += trigger.PAUSE_AFTER_FAILURE
    with django_capture_on_commit_callbacks(execute=True):
        queue("c@example.org")
    assert len(responses.calls) == 2


@responses.activate
def test_a_refusal_from_google_is_logged_and_swallowed(
    on, django_capture_on_commit_callbacks, db, caplog
):
    responses.post(RUN_URL, json={"error": {"message": "Permission denied"}}, status=403)
    with (
        caplog.at_level(logging.WARNING, logger=trigger.logger.name),
        django_capture_on_commit_callbacks(execute=True),
    ):
        queue()
    assert "answered 403" in caplog.text
    assert "Permission denied" in caplog.text
    assert EmailMessage.objects.count() == 1


@responses.activate
def test_missing_credentials_are_a_logged_warning_not_an_error(
    on, monkeypatch, django_capture_on_commit_callbacks, db, caplog
):
    from google.auth.exceptions import DefaultCredentialsError

    def refuse(scopes=None):
        raise DefaultCredentialsError("no credentials")

    monkeypatch.setattr("google.auth.default", refuse)
    with (
        caplog.at_level(logging.WARNING, logger=trigger.logger.name),
        django_capture_on_commit_callbacks(execute=True),
    ):
        queue()
    assert "DefaultCredentialsError" in caplog.text
    assert len(responses.calls) == 0


def test_it_asks_for_the_cloud_platform_scope(on, monkeypatch):
    asked = []

    def default(scopes=None):
        asked.append(scopes)
        return Credentials(token="t"), "p"

    monkeypatch.setattr("google.auth.default", default)
    trigger._session.cache_clear()
    trigger._session()
    assert asked == [["https://www.googleapis.com/auth/cloud-platform"]]


@responses.activate
def test_the_call_is_given_a_short_timeout(on, django_capture_on_commit_callbacks, db, monkeypatch):
    seen = {}
    real_send = requests.Session.send

    def spy(self, request, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        return real_send(self, request, **kwargs)

    responses.post(RUN_URL, status=200)
    monkeypatch.setattr(requests.Session, "send", spy)
    with django_capture_on_commit_callbacks(execute=True):
        queue()
    assert seen["timeout"] == trigger.TIMEOUT_SECONDS == 2


@pytest.mark.django_db
@responses.activate
def test_the_worker_does_not_start_another_worker(on, registry):
    """Reminders are queued inside the worker's own pass, which delivers them itself."""
    responses.post(RUN_URL, status=200)
    seen = []

    def reminder(now):
        seen.append(trigger._throttle.enabled)
        send(None, recipients_for("ada@example.org"), CONTENT, event="x")

    jobs.job("reminder", every=timedelta(hours=1))(reminder)
    call_command("run_worker", "--once")

    assert seen == [False]
    assert len(responses.calls) == 0
    assert trigger._throttle.enabled is True  # put back afterwards, as the signal handlers are
    assert EmailMessage.objects.count() == 1
