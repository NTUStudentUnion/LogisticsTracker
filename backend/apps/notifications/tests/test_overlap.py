"""Overlapping worker passes.

Cloud Scheduler starts a Cloud Run job for the worker every minute whether or not the last one has
finished, and Cloud Run retries a task that fails, so two passes can be running together. These
tests run them together for real (threads, each with its own database connection, against
PostgreSQL) because the property is about row locks, which a mock cannot show:

* an email is never sent twice, and a pass never waits for a message another pass is sending.

`django_db(transaction=True)` lets the threads see each other's committed rows.
"""

import threading

import pytest
from django.db import connections

from apps.notifications import service
from apps.notifications.models import EmailMessage

from .test_service import CONTENT

pytestmark = pytest.mark.django_db(transaction=True)

PATIENCE = 20  # seconds a test waits for a thread before deciding it is stuck


class Background(threading.Thread):
    """`work()` in a thread of its own, so with a database connection of its own (closed when it
    ends, or the test's teardown would wait for it)."""

    def __init__(self, work):
        super().__init__(daemon=True)
        self.work = work
        self.result = self.error = None

    def run(self):
        try:
            self.result = self.work()
        except BaseException as exc:  # reported by finish(), in the test's own thread
            self.error = exc
        finally:
            connections.close_all()

    def finish(self):
        """Wait for it. A thread that raised, or that is still running after PATIENCE seconds
        (waiting for something it should not wait for), fails the test."""
        self.join(timeout=PATIENCE)
        assert not self.is_alive(), "a thread is stuck"
        if self.error is not None:
            raise self.error
        return self.result


def together(count, work):
    """Run `work(i)` in `count` threads that start at the same moment; return the results in
    order."""
    start = threading.Barrier(count)

    def run(i):
        start.wait(timeout=PATIENCE)
        return work(i)

    threads = [Background(lambda i=i: run(i)) for i in range(count)]
    for thread in threads:
        thread.start()
    return [thread.finish() for thread in threads]


class Recorder:
    """A transport that remembers every message it was asked to send, and is slow about it so that
    passes started together really are inside `send` together."""

    def __init__(self, delay=0.05):
        self.delay = delay
        self.sent: list[int] = []
        self._lock = threading.Lock()

    def send(self, message):
        threading.Event().wait(self.delay)
        with self._lock:
            self.sent.append(message.pk)


def queue_mail(count):
    for i in range(count):
        service.send(None, service.recipients_for(f"p{i}@example.org"), CONTENT, event="x")
    return sorted(EmailMessage.objects.values_list("pk", flat=True))


# --- Email ---------------------------------------------------------------------------------------
def test_passes_that_start_together_send_every_email_exactly_once(monkeypatch):
    ids = queue_mail(8)
    transport = Recorder()
    monkeypatch.setattr(service, "get_transport", lambda: transport)

    processed = together(4, lambda i: service.deliver_pending())

    assert sorted(transport.sent) == ids  # each message once: no gaps, no repeats
    assert sum(processed) == len(ids)
    assert set(EmailMessage.objects.values_list("status", "attempts")) == {("sent", 1)}


def test_a_pass_does_not_wait_for_a_message_another_pass_is_sending(monkeypatch):
    (only,) = queue_mail(1)
    sending, release = threading.Event(), threading.Event()
    sent: list[int] = []

    class Slow:
        def send(self, message):
            sent.append(message.pk)
            sending.set()
            assert release.wait(timeout=PATIENCE)

    monkeypatch.setattr(service, "get_transport", lambda: Slow())
    first = Background(service.deliver_one)
    first.start()
    try:
        assert sending.wait(timeout=PATIENCE)
        # A second pass arrives while the first is inside the mail server. It must neither send the
        # message again nor sit waiting for the first to finish.
        assert together(1, lambda i: service.deliver_one()) == [None]
        assert sent == [only] and first.is_alive()
    finally:
        release.set()
        first.finish()
    assert EmailMessage.objects.get().status == EmailMessage.Status.SENT
    assert sent == [only]


def test_a_second_pass_takes_the_next_message_while_the_first_is_sending_one(monkeypatch):
    first_id, second_id = queue_mail(2)
    sending, release = threading.Event(), threading.Event()
    sent: list[int] = []

    class Slow:
        def send(self, message):
            sent.append(message.pk)
            if message.pk == first_id:
                sending.set()
                assert release.wait(timeout=PATIENCE)

    monkeypatch.setattr(service, "get_transport", lambda: Slow())
    first = Background(service.deliver_one)
    first.start()
    try:
        assert sending.wait(timeout=PATIENCE)
        (delivered,) = together(1, lambda i: service.deliver_one().pk)
        assert delivered == second_id  # not the one the first pass holds
    finally:
        release.set()
        first.finish()
    assert sorted(sent) == [first_id, second_id]
