"""Where the database is, chosen by environment.

Kept apart from `settings.py` so it can be tested without importing settings. There are two ways to
say where PostgreSQL is, and exactly one may be used:

    DATABASE_URL      `postgres://user:password@host:5432/name`. What the dev stack
                      (Compose) and CI use. The default when nothing is set.
    DB_* variables    `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` (and optionally `DB_PORT`).
                      What Cloud Run uses with Cloud SQL, where `DB_HOST` is the directory of the
                      unix socket that Cloud Run mounts: `/cloudsql/PROJECT:REGION:INSTANCE`.

Why separate variables rather than a URL for Cloud SQL: Cloud Run reads the password from Secret
Manager into its own environment variable, and cannot splice a secret into another variable's text,
so a URL would have to be built (and its password percent-encoded) outside Cloud Run, then live in a
plain value that a log line or an error report could print. Separate variables keep the password
where it is a secret and out of anything shaped like a URL. libpq reads a host that starts with `/`
as the directory of a unix socket, and adds the file name (`.s.PGSQL.5432`) itself.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import environ
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

POSTGRES_ENGINE = "django.db.backends.postgresql"
DEFAULT_URL = "postgres://tracker:tracker@db:5432/tracker"

# Seconds libpq may take to connect (the whole attempt, including the handshake), for the DB_*
# form. Without it a database that is down leaves a request waiting until Cloud Run's own timeout.
CONNECT_TIMEOUT = 10

# Seconds a connection is kept for reuse between requests (Django's CONN_MAX_AGE). Cloud Run only
# gives an instance CPU while it serves a request, so a long-lived idle connection is wasted at
# best and stale at worst; `CONN_HEALTH_CHECKS` (always on, see settings.py) replaces a dead one
# before it is used.
DEFAULT_CONN_MAX_AGE = 60


def database_config(env: Mapping[str, str], default_url: str = DEFAULT_URL) -> dict[str, Any]:
    """The `DATABASES["default"]` entry for this environment. Blank counts as not set, as for the
    other optional settings. Setting both forms, or half of the DB_* form, stops start-up."""
    url = env.get("DATABASE_URL", "").strip()
    host = env.get("DB_HOST", "").strip()
    other = [name for name in ("DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD") if env.get(name)]

    if url and (host or other):
        raise ImproperlyConfigured(
            "Set DATABASE_URL or the DB_* variables (DB_HOST, DB_NAME, DB_USER, DB_PASSWORD), "
            "not both: it would be a guess which one wins."
        )
    if not host:
        if other:
            raise ImproperlyConfigured(f"{', '.join(other)} set without DB_HOST.")
        return environ.Env.db_url_config(url or default_url)

    missing = [name for name in ("DB_NAME", "DB_USER") if not env.get(name, "").strip()]
    if missing:
        raise ImproperlyConfigured(f"DB_HOST is set, so {' and '.join(missing)} must be too.")
    if ".s.PGSQL." in host:
        raise ImproperlyConfigured(
            "DB_HOST must be the socket's directory (for Cloud SQL, /cloudsql/PROJECT:REGION:"
            "INSTANCE), not the socket file inside it: the driver adds the file name."
        )
    return {
        "ENGINE": POSTGRES_ENGINE,
        "NAME": env["DB_NAME"].strip(),
        "USER": env["DB_USER"].strip(),
        # Not stripped: a password may legitimately start or end with a space.
        "PASSWORD": env.get("DB_PASSWORD", ""),
        "HOST": host,
        "PORT": _port(env.get("DB_PORT", "")),
        "OPTIONS": {"connect_timeout": CONNECT_TIMEOUT},
    }


def _port(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) < 65536:
        raise ImproperlyConfigured(f"DB_PORT must be a port number from 1 to 65535, not {raw!r}.")
    return raw


def conn_max_age(env: Mapping[str, str]) -> int:
    """`DB_CONN_MAX_AGE`: whole seconds, 0 or more; blank means the default.

    With a pool (`DB_POOL_MAX_SIZE`) the answer is always 0: Django's pool refuses a persistent
    connection, because the pool is what keeps connections now, and a connection a request has
    finished with must go back to it at once. Asking for more than 0 next to a pool stops start-up
    rather than being quietly ignored."""
    raw = env.get("DB_CONN_MAX_AGE", "").strip()
    if raw and (not raw.isascii() or not raw.isdigit()):
        raise ImproperlyConfigured(
            f"DB_CONN_MAX_AGE must be a whole number of seconds, 0 or more, not {raw!r}."
        )
    if pool_max_size(env):
        if raw and int(raw) != 0:
            raise ImproperlyConfigured(
                "DB_CONN_MAX_AGE must be 0 or unset when DB_POOL_MAX_SIZE is set: the pool keeps "
                "the connections, and a request gives its connection back when it ends."
            )
        return 0
    return int(raw) if raw else DEFAULT_CONN_MAX_AGE


# --- The connection pool: off unless DB_POOL_MAX_SIZE is set --------------------------------------
#
# Without a pool (the default, and always in development, the tests, and the `migrate` and `worker`
# jobs) every gunicorn thread keeps a connection of its own for CONN_MAX_AGE seconds, whether or
# not the request it is serving uses the database. The pool is one per gunicorn worker process,
# shared by that process's threads: a request borrows a connection when it first needs one and
# gives it back when it ends, so a service can run more threads than it has connections. It exists
# for a small Cloud SQL tier (25 connections in all): see deploy/gcp/AGENTS.md and
# docs/decisions.md. The numbers below come from psycopg_pool 3.3's own source (the reason is
# beside each) and are exercised by tests with real connections (apps/core/tests/test_db_pool.py).

# The most connections one gunicorn worker may hold (its pool's `max_size`). There is no point
# above the number of threads, which gunicorn.conf.py limits to 64.
POOL_LIMIT = 64

# Seconds a request waits for a connection when every one is out (or none can be made). It is the
# answer to "what does a thread do when the pool is empty": it waits this long, then the request
# is refused with a 503 and a Retry-After (apps/core/dbpool.py). Long enough for the slowest
# ordinary request ahead of it to finish and for a new connection to be opened (CONNECT_TIMEOUT is
# 10); far short of gunicorn's 120 seconds, so a busy pool never looks like a hung worker.
POOL_TIMEOUT = 10.0

# No connection is opened at start-up and none is kept in reserve (`min_size=0`). A new Cloud Run
# instance, or one that has sat idle, then holds nothing it is not using, and a pool that is never
# asked for a connection never opens one. The price is one connection set-up (a few milliseconds
# through the Cloud SQL socket) for the first request after the pool was empty. A positive minimum
# would be refilled in the background after every connection the server closed, which is work for
# threads that Cloud Run does not run between requests (below) and connections nobody is using.
POOL_MIN_SIZE = 0

# A connection is closed when it comes back to the pool after this many seconds (psycopg_pool
# looks at its age on return, so this needs no background thread) and replaced when one is next
# needed. It bounds how long a PostgreSQL backend lives (memory it has grown, a Cloud SQL
# maintenance restart it would otherwise have to discover by failing). Thirty minutes is a
# judgement, not a measurement: long enough that reconnecting is no cost, short enough to matter.
# The library adds up to 5% of random jitter, so the connections never expire together.
POOL_MAX_LIFETIME = 1800.0

# A connection above `min_size` that was not needed during this many seconds is closed, one per
# interval (psycopg_pool's `ShrinkPool` task). That task is a background thread, and Cloud Run
# only gives an instance CPU while it is serving a request (`cpu_always_allocated` is false), so
# it runs when a request wakes the instance, not on time: **the pool cannot be relied on to shrink
# while the instance is idle**, and an idle instance may keep up to `max_size` connections per
# worker until it is stopped. That is why the Terraform budget counts `max_size`, never an average
# (deploy/gcp/terraform/locals.tf). What this does is let a busy instance give some back in a lull.
POOL_MAX_IDLE = 60.0

# After a connection could not be opened, the pool retries in the background with a growing pause
# (1, 2, 4 ... seconds) for this long, then gives the attempt up, so that the next request to find
# the pool empty starts a fresh one. The library's default is five minutes: the retries then go on
# for five minutes with pauses that grow to a minute, and while one is pending no request starts
# another, so after a database outage that has ended requests are refused until a pause runs out
# (measured: apps/core/AGENTS.md, "Where the database is"). Ten seconds, the same as the wait,
# means a request that waited the whole POOL_TIMEOUT has seen the attempt given up.
POOL_RECONNECT_TIMEOUT = POOL_TIMEOUT


def pool_max_size(env: Mapping[str, str]) -> int:
    """`DB_POOL_MAX_SIZE`: the most connections one gunicorn worker process may hold. Blank or 0
    means no pool, which is exactly how the application behaved before there was one."""
    raw = env.get("DB_POOL_MAX_SIZE", "").strip()
    if not raw:
        return 0
    if not raw.isascii() or not raw.isdigit() or int(raw) > POOL_LIMIT:
        raise ImproperlyConfigured(
            f"DB_POOL_MAX_SIZE must be a whole number from 0 (no pool) to {POOL_LIMIT}, "
            f"not {raw!r}."
        )
    return int(raw)


def check_connection(connection) -> None:
    """The pool's `check`: run when a connection is borrowed, so one the server has closed is
    replaced before a request can use it (Django passes `check_connection` itself when
    CONN_HEALTH_CHECKS is on; this is that, plus one thing).

    After a long idle spell (a database restart, a Cloud SQL maintenance window) every connection
    in the pool is usually dead, not one. psycopg_pool finds them one at a time and pauses longer
    after each failure (0, 1, 2, 4 ... seconds), so a request meeting four dead connections waited
    about seven seconds and one meeting more could run out of its POOL_TIMEOUT with live connections
    on the way. So when the check fails, every other idle connection is tested at once
    (`ConnectionPool.check`: it takes them out, tests each, returns the good ones and has the bad
    ones replaced in the background), and the borrow goes on with a pool that holds only good ones.
    The connection that failed is still dropped by the pool itself, because the check re-raises."""
    from psycopg_pool import ConnectionPool

    try:
        ConnectionPool.check_connection(connection)
    except Exception:
        pool = getattr(connection, "_pool", None)
        if pool is not None:
            try:
                pool.check()
            except Exception:  # the borrow that is under way must see the original failure
                logger.warning("checking the other pooled connections failed", exc_info=True)
        raise


def pool_options(env: Mapping[str, str]) -> dict[str, Any] | None:
    """The `OPTIONS["pool"]` entry for this environment: None (no pool) unless DB_POOL_MAX_SIZE is
    set. Django builds the pool lazily, in the first thread that needs a connection, so it is
    created after gunicorn has forked a worker (deploy/gcp/gunicorn.conf.py keeps `preload_app` off
    for that reason): a pool must never be shared between processes."""
    max_size = pool_max_size(env)
    if not max_size:
        return None
    return {
        "min_size": POOL_MIN_SIZE,
        "max_size": max_size,
        "timeout": POOL_TIMEOUT,
        "max_lifetime": POOL_MAX_LIFETIME,
        "max_idle": POOL_MAX_IDLE,
        "reconnect_timeout": POOL_RECONNECT_TIMEOUT,
        "check": check_connection,
        "name": "default",
    }
