"""Refreshing an OAuth connection from several connections at once, with real database connections.

`test_oauth.py` shows the rules one request at a time; these are about what the row lock must
guarantee when two requests with the same refresh token arrive together (two workers of one
assistant, or a retry that overlaps the request it repeats): they cannot both rotate from the same
state, the second is answered as a retry of the first, the connection stays, and every answer the
client may keep still works. A mock cannot show a row lock, so these use threads with a connection
each, PostgreSQL and `django_db(transaction=True)`, as `test_token_touch.py` does.
"""

import threading

import pytest
from django.db import connections

from apps.accounts import oauth, services, tokens
from apps.accounts.models import OAuthConnection
from apps.accounts.tests.test_oauth import connect

pytestmark = pytest.mark.django_db(transaction=True)

PATIENCE = 20  # seconds before a test decides a thread is stuck
QUICK = 1.5  # seconds a request that must be waiting for the row is given to prove it is


class Background(threading.Thread):
    """`work()` in a thread, so on a database connection of its own (closed when it ends)."""

    def __init__(self, work):
        super().__init__(daemon=True)
        self.work = work
        self.error: BaseException | None = None
        self.result = None

    def run(self):
        try:
            self.result = self.work()
        except BaseException as exc:  # reported by finish(), in the test's own thread
            self.error = exc
        finally:
            connections.close_all()

    def finish(self, timeout=PATIENCE):
        self.join(timeout=timeout)
        assert not self.is_alive(), "a thread is stuck"
        if self.error is not None:
            raise self.error
        return self.result


def refresh_together(client, secret, count):
    """`count` refreshes with the same token, started at the same moment. Returns their grants."""
    start = threading.Barrier(count)

    def one():
        start.wait(timeout=PATIENCE)
        return oauth.refresh(client_id=client.client_id, refresh_token=secret)

    threads = [Background(one) for _ in range(count)]
    for thread in threads:
        thread.start()
    return [thread.finish() for thread in threads]


def test_two_refreshes_at_the_same_moment_both_get_working_tokens_and_the_connection_lives(member):
    first, _, client = connect(member)
    a, b = refresh_together(client, first.refresh_token, 2)
    assert a.refresh_token != b.refresh_token and a.access_token != b.access_token
    assert OAuthConnection.objects.get().revoked_at is None
    for grant in (a, b):
        assert services.authenticate_bearer(grant.access_token) is not None
    # the client keeps one of the two refresh tokens, it does not matter which, and it still works
    kept = oauth.refresh(client_id=client.client_id, refresh_token=a.refresh_token)
    assert services.authenticate_bearer(kept.access_token) is not None
    assert OAuthConnection.objects.get().revoked_at is None


def test_the_other_answer_works_just_as_well(member):
    first, _, client = connect(member)
    _, b = refresh_together(client, first.refresh_token, 2)
    kept = oauth.refresh(client_id=client.client_id, refresh_token=b.refresh_token)
    assert services.authenticate_bearer(kept.access_token) is not None


def test_a_crowd_of_refreshes_with_one_token_all_get_an_answer_and_the_connection_lives(member):
    first, _, client = connect(member)
    answers = refresh_together(client, first.refresh_token, 6)  # raises if any of them failed
    assert len({grant.refresh_token for grant in answers}) == 6
    assert OAuthConnection.objects.get().revoked_at is None
    # never more than the expected token, the previous one and one alternate are remembered
    row = OAuthConnection.objects.get()
    assert len({row.refresh_hash, row.previous_refresh_hash, row.alternate_refresh_hash}) == 3


def test_a_second_request_waits_for_the_first_and_is_then_answered_as_its_retry(
    member, monkeypatch
):
    """The first request is held up half way through its rotation (while it holds the connection's
    row). The second must not judge the token from what it read before: it queues on the row, then
    sees the rotation the first made, and is answered as a retry, so both answers stay good. Without
    the lock it would rotate from the same state, commit first, and have its answer overwritten."""
    first, _, client = connect(member)
    inside, proceed = threading.Event(), threading.Event()
    real_issue, gate = oauth._issue, {"first": True}

    def slow_first_issue(*args, **kwargs):
        if gate["first"]:
            gate["first"] = False
            inside.set()
            assert proceed.wait(timeout=PATIENCE)
        return real_issue(*args, **kwargs)

    monkeypatch.setattr(oauth, "_issue", slow_first_issue)

    def refresh():
        return oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)

    one = Background(refresh)
    one.start()
    assert inside.wait(timeout=PATIENCE)
    two = Background(refresh)
    two.start()
    two.join(timeout=QUICK)  # it has had time to finish had it not been waiting for the row
    proceed.set()
    a, b = one.finish(), two.finish()
    row = OAuthConnection.objects.get()
    assert {row.refresh_hash, row.alternate_refresh_hash} == {
        tokens.hash_token(a.refresh_token),
        tokens.hash_token(b.refresh_token),
    }
    assert row.revoked_at is None
