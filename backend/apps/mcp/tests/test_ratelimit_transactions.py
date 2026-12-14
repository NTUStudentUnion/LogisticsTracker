"""What the request limit does to the database, shown with real concurrent connections.

The limit counts in a table that every instance shares (`ratelimit.py`). That is only sound if the
charge is made the way its module says: in autocommit, so it is committed at once and its row lock
is not held for the rest of the request. If it were made inside the request's transaction (which is
what `ATOMIC_REQUESTS` would do to it), then

* the person's counter row would be locked until a slow tool call finished, so their other calls
  would queue behind it (the trap `last_used_at` fell into, see `apps/accounts`);
* a request that failed and rolled back would roll its charge back too, so a loop of failing calls
  would never be limited; and
* a second connection would be needed to avoid both, and each thread pins one of only a few
  database connections.

A mock cannot show any of that: these tests use threads with a connection each, PostgreSQL, and
`django_db(transaction=True)` so that the threads see one another's committed rows. They were
checked by removing `non_atomic_requests` from the view and from the registration route: the
first test (the lock held through a slow tool call), the test of the exemption itself and the
registration test then fail.
"""

import json
import threading

import pytest
from django.db import connections

from apps.catalog.models import Committee
from apps.mcp import oauth_views, protocol, ratelimit
from apps.mcp.models import RateCounter
from apps.mcp.tests.conftest import modern
from apps.mcp.urls import register
from apps.mcp.views import mcp_endpoint

pytestmark = pytest.mark.django_db(transaction=True)

PATIENCE = 20  # seconds before a test decides a thread is stuck
QUICK = 5  # seconds within which something that is not waiting for anything must finish


class Background(threading.Thread):
    """`work()` in a thread of its own, so on a database connection of its own (closed when it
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

    def finish(self, timeout=PATIENCE):
        self.join(timeout=timeout)
        assert not self.is_alive(), "a thread is stuck"
        if self.error is not None:
            raise self.error
        return self.result


def start(work):
    thread = Background(work)
    thread.start()
    return thread


def call(name, arguments=None):
    return modern("tools/call", {"name": name, "arguments": arguments or {}})


WHOAMI = call("whoami")


@pytest.fixture
def secret(issue_key, member):
    return issue_key(member, "read")[1]


def hits_of(user):
    return RateCounter.objects.get(key=f"user:{user.pk}").hits


class SlowTool:
    """A tool that says it has started and then waits to be let go, as a slow tool call does."""

    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()

    def __call__(self, ctx, arguments):
        self.started.set()
        assert self.release.wait(PATIENCE), "never released"
        return {"done": True}


def test_the_charge_is_committed_and_holds_no_lock_while_the_tool_is_still_running(
    mcp, secret, member, temp_tool
):
    slow = SlowTool()
    temp_tool(name="probe_slow", handler=slow)
    first = start(lambda: mcp(secret, call("probe_slow")))
    try:
        assert slow.started.wait(PATIENCE), "the tool never started"

        # Seen from another connection while the call is in flight: it is committed already.
        assert hits_of(member) == 1

        # The same person's next call is neither queued behind the first nor held up by its lock.
        second = start(lambda: mcp(secret, WHOAMI))
        assert second.finish(QUICK).status == 200
        assert hits_of(member) == 2
    finally:
        slow.release.set()
    assert first.finish().status == 200
    assert hits_of(member) == 2


def test_a_charge_in_a_request_that_fails_stays_but_the_work_of_the_request_does_not(
    mcp, secret, member, monkeypatch
):
    """An error that escapes the protocol layer rolls the request back (see the view), and the
    request's charge, committed before it began, stays: a loop of failing calls is still counted."""

    def explode(*args, **kwargs):
        Committee.objects.create(name="Should not stay")
        raise RuntimeError("kaboom")

    monkeypatch.setattr(protocol, "handle", explode)
    reply = mcp(secret, WHOAMI)
    assert reply.status == 500
    assert hits_of(member) == 1
    assert not Committee.objects.filter(name="Should not stay").exists()


def test_a_call_that_is_refused_for_being_over_the_limit_is_counted_too(
    mcp, secret, member, settings
):
    settings.MCP_RATE_LIMIT_PER_MINUTE = 1
    assert mcp(secret, WHOAMI).status == 200
    assert mcp(secret, WHOAMI).status == 429
    assert mcp(secret, WHOAMI).status == 429
    assert hits_of(member) == 3


def test_concurrent_charges_are_all_counted(member):
    """The count is one atomic statement, so callers that arrive together cannot lose one
    another's increments (a cache's read-then-write `incr` can)."""
    callers = 12
    start_together = threading.Barrier(callers)

    def charge(i):
        start_together.wait(timeout=PATIENCE)
        for _ in range(10):
            ratelimit.charge(member.pk)

    threads = [start(lambda i=i: charge(i)) for i in range(callers)]
    for thread in threads:
        thread.finish()
    assert hits_of(member) == callers * 10


def test_concurrent_charges_each_get_their_own_count(member, settings):
    """Of N calls that start together against a limit of K, exactly K are let through."""
    settings.MCP_RATE_LIMIT_PER_MINUTE = 5
    callers = 12
    start_together = threading.Barrier(callers)

    def charge():
        start_together.wait(timeout=PATIENCE)
        return ratelimit.charge(member.pk)

    threads = [start(charge) for _ in range(callers)]
    answers = [thread.finish() for thread in threads]
    assert answers.count(None) == 5


def test_the_endpoints_that_charge_a_limit_are_exempt_from_atomic_requests():
    """The property above hangs on this: `ATOMIC_REQUESTS` would put the charge inside the request's
    transaction."""
    assert "default" in mcp_endpoint._non_atomic_requests
    assert "default" in register._non_atomic_requests


def test_the_registration_charge_is_committed_before_the_request_is_over(monkeypatch):
    """The open registration endpoint shares one counter between everybody; it must not be held
    until the end of a registration, nor rolled back with it."""
    started, release = threading.Event(), threading.Event()

    def slow_registration(metadata):
        started.set()
        assert release.wait(PATIENCE), "never released"
        raise oauth_views.oauth.OAuthError("invalid_redirect_uri", "not today")

    monkeypatch.setattr(oauth_views.oauth, "register_client", slow_registration)
    from django.test import Client

    def post():
        return Client().post(
            "/api/oauth/register",
            data=json.dumps({"redirect_uris": ["https://claude.ai/cb"]}),
            content_type="application/json",
        )

    first = start(post)
    try:
        assert started.wait(PATIENCE)
        assert RateCounter.objects.get(key="shared:oauth-register").hits == 1  # already committed
        second = start(lambda: ratelimit.charge_shared("oauth-register", 1000))
        assert second.finish(QUICK) is None  # not queued behind the first registration
    finally:
        release.set()
    assert first.finish().status_code == 400
    assert RateCounter.objects.get(key="shared:oauth-register").hits == 2
