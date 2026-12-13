"""What the `last_used_at` write does to the database, shown with real concurrent connections.

`authenticate_bearer` notes that a key was used, at most once a minute, from a
`transaction.on_commit` hook (see `test_tokens.py` for the rules and why it is not made inside the
request). These tests are about the lock that write needs, which a mock cannot show: threads with a
connection each, PostgreSQL, and `django_db(transaction=True)` so that the threads see one another's
committed rows.

What they pin down. The hook runs after the request's transaction has committed, in autocommit, so
the `UPDATE` holds the key's row lock for one statement only. But it runs *before the response is
sent*, and if another transaction holds that row's lock at that moment (the owner revoking the key
does: `revoke_token` locks it `FOR UPDATE` until its own request commits), a plain `UPDATE` queued
behind it and the assistant's reply waited for the revoke. The wait was bounded by the other
transaction, not unbounded, but "last used" is a display field and nothing is worth waiting for, so
the write now skips a key whose row is locked (`SELECT ... FOR UPDATE SKIP LOCKED`) and the next
call writes it.
"""

import threading
from datetime import timedelta

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.utils import timezone

from apps.accounts import services
from apps.accounts.models import AccessToken

pytestmark = pytest.mark.django_db(transaction=True)

PATIENCE = 20  # seconds before a test decides a thread is stuck
QUICK = 3  # seconds within which a write that is not waiting for anything must finish


@pytest.fixture
def issued(member):
    return services.create_token(member, name="Laptop assistant")


def last_used(issued):
    return AccessToken.objects.get(pk=issued.token.pk).last_used_at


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


def run(work, timeout=PATIENCE):
    """Run `work()` on its own connection to the end, and return what it returned."""
    thread = Background(work)
    thread.start()
    return thread.finish(timeout)


class RowLockHeld:
    """Another transaction that holds the key's row lock, as `revoke_token` does until its request
    commits, for as long as the `with` block lasts."""

    def __init__(self, token):
        self.token = token
        self.locked, self.release = threading.Event(), threading.Event()
        self.thread = Background(self._hold)

    def _hold(self):
        with transaction.atomic():
            AccessToken.objects.select_for_update().get(pk=self.token.pk)
            self.locked.set()
            assert self.release.wait(timeout=PATIENCE)

    def __enter__(self):
        self.thread.start()
        assert self.locked.wait(timeout=PATIENCE)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.thread.finish()


# --- (a) After the request commits ---------------------------------------------------------------
def test_the_write_runs_after_the_commit_in_autocommit_and_leaves_no_lock_behind(
    issued, monkeypatch
):
    """The hook is not run inside the request's transaction, so the row lock lasts one statement."""
    seen: dict[str, bool] = {}
    real = services._write_last_used

    def spy(token, now):
        seen["in_atomic_block"] = connection.in_atomic_block
        seen["autocommit"] = connection.get_autocommit()
        real(token, now)

    monkeypatch.setattr(services, "_write_last_used", spy)
    with transaction.atomic():
        services.authenticate_bearer(issued.secret)
        assert seen == {}  # asked for, not made
    assert seen == {"in_atomic_block": False, "autocommit": True}
    assert last_used(issued) is not None

    def take_the_row_at_once():
        with transaction.atomic():  # NOWAIT: raises if anyone still holds the row
            AccessToken.objects.select_for_update(nowait=True).get(pk=issued.token.pk)

    run(take_the_row_at_once)


# --- (b) While someone else holds the row ---------------------------------------------------------
def test_a_write_that_finds_the_key_locked_skips_instead_of_waiting(issued):
    """The revoke is mid-way (its transaction holds the row). The write must return at once and
    leave the field alone; with a plain `UPDATE` it sat behind the revoke until the revoke ended."""
    now = timezone.now()
    with RowLockHeld(issued.token):
        writer = Background(lambda: services._write_last_used(issued.token, now))
        writer.start()
        writer.join(timeout=QUICK)
        waited = writer.is_alive()
    writer.finish()  # (the lock is released now, so even a waiting writer ends here)
    assert not waited, "the last-used write waited for another transaction's row lock"
    assert last_used(issued) is None  # skipped, not written afterwards either


def test_the_next_use_writes_it_once_the_lock_is_gone(issued):
    now = timezone.now()
    with RowLockHeld(issued.token):
        run(lambda: services._write_last_used(issued.token, now), timeout=QUICK)
    assert last_used(issued) is None
    services._write_last_used(issued.token, now + timedelta(seconds=1))
    assert last_used(issued) == now + timedelta(seconds=1)


def test_a_use_while_the_owner_revokes_is_served_without_waiting_and_the_revoke_is_not_held_up(
    issued, member
):
    """End to end through `authenticate_bearer`, as the endpoint calls it. The revoke holds the row;
    a call authenticated meanwhile (the row is read without a lock, so it still is) leaves its
    transaction, which runs the commit hook, in moments, and the revoke then goes through."""
    revoking, finish_revoke = threading.Event(), threading.Event()
    outcome: dict[str, object] = {}

    def revoke_slowly():
        with transaction.atomic():
            outcome["revoked"] = services.revoke_token(issued.token, member).revoked_at
            revoking.set()
            assert finish_revoke.wait(timeout=PATIENCE)

    def an_assistant_call():
        with transaction.atomic():
            outcome["found"] = services.authenticate_bearer(issued.secret) is not None
        # leaving the block ran the commit hook: it skipped, or this thread would still be here

    slow_revoke = Background(revoke_slowly)
    slow_revoke.start()
    try:
        assert revoking.wait(timeout=PATIENCE)
        run(an_assistant_call, timeout=QUICK)
    finally:
        finish_revoke.set()
        slow_revoke.finish()
    assert outcome["found"] is True  # it was authenticated before the revoke committed
    assert services.authenticate_bearer(issued.secret) is None  # and now the key is refused
    assert last_used(issued) is None


# --- (c) Everything else about the write is as it was --------------------------------------------
def test_calls_arriving_together_write_it_once_and_none_fails(issued):
    now = timezone.now()
    together = threading.Barrier(8)

    def call():
        together.wait(timeout=PATIENCE)
        services._write_last_used(issued.token, now)

    threads = [Background(call) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.finish()  # raises the error of any that failed
    # One of them held the row and wrote; the rest skipped it or found it fresh. Never none.
    assert last_used(issued) == now


def test_the_write_still_only_touches_a_stale_key(issued):
    """The conditional part is unchanged: a key used within the minute is left as it was."""
    first = timezone.now()
    services._write_last_used(issued.token, first)
    services._write_last_used(issued.token, first + timedelta(seconds=30))
    assert last_used(issued) == first
    services._write_last_used(issued.token, first + timedelta(seconds=61))
    assert last_used(issued) == first + timedelta(seconds=61)


def test_the_token_in_hand_is_marked_when_the_write_happens(issued):
    now = timezone.now()
    services._write_last_used(issued.token, now)
    assert issued.token.last_used_at == now


def test_an_unrelated_database_error_is_not_swallowed_by_the_skip(issued, monkeypatch):
    """Skipping is for a locked row only; any other failure still raises (the commit hook is
    `robust`, so it is logged and never fails the request, see `test_tokens.py`)."""

    def broken(*args, **kwargs):
        raise DatabaseError("the connection dropped")

    monkeypatch.setattr(AccessToken.objects, "select_for_update", broken, raising=False)
    with pytest.raises(DatabaseError):
        services._write_last_used(issued.token, timezone.now())
