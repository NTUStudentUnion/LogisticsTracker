"""A request limit for the MCP endpoint (and for open OAuth registration), counted in PostgreSQL.

An assistant in a loop can call a tool thousands of times a minute, and every call costs database
work, so each person gets `MCP_RATE_LIMIT_PER_MINUTE` requests a minute (a batch costs one per
message). The count is a fixed 60-second window.

It counts per *person*, the owner of the key, not per key. A key acts as its owner and a person may
hold ten of them, so a per-key count would give someone with ten keys ten allowances, and a hijacked
or looping assistant could simply be handed more keys. All of a person's keys share the one
allowance; two people never share one.

**Where the count lives, and why.** In a table (`RateCounter`, one row per limit), not in Django's
cache. The default cache is each process's own memory, which on Cloud Run is one instance's: every
instance would count separately and a service that had scaled to zero would have forgotten
everything, so the limit meant little. The database is the one thing every instance shares, and
there is no Redis. Each charge is **one statement**,
`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`, so it is atomic: concurrent calls from one
person cannot lose each other's counts (a cache's read-then-write `incr` can), and it needs no lock
held by us.

**The charge commits by itself.** It is made in autocommit, on the connection the request already
has, before the request's own transaction begins (`views.mcp_endpoint` is not wrapped in
`ATOMIC_REQUESTS` and opens its transaction only around the tool call). So the row lock the
statement takes is released at once, not at the end of a slow tool call (which would queue that
person's other calls behind it), and a request that fails and rolls back still keeps its charge (a
loop of failing calls is still limited). The registration endpoint is arranged the same way in
`urls.py`. If this is ever called inside a transaction anyway (a test's own), the charge runs in a
savepoint, so a database error cannot poison the caller's transaction, but then it commits with
the caller.

What it is and is not:

- It is **shared by every instance and survives a restart or scaling to zero**: a person gets
  `MCP_RATE_LIMIT_PER_MINUTE` requests a minute in total, however many instances there are.
- It is exact to the request (the upsert is atomic), but it is still a **backstop, not a quota**. A
  fixed window lets a client use the limit at the end of one minute and again at the start of the
  next, so a burst of twice the limit is possible across the boundary, and the window is the
  server's clock, not the client's. A refused request still counts, so a client that keeps
  hammering stays refused.
- It costs **one short write per charged request** (a batch is charged twice, once on arrival and
  once for the rest of its messages).

**It fails open.** If the count cannot be made (the database is unreachable, the table is missing
during a rollback), the request is let through and a warning is logged, rather than answering every
call with an error: the limit is a backstop against a looping assistant, and a backstop must not be
what takes the feature down. The warning names the kind of failure and the person's id, never
anything a client sent. (If the database is down the request fails a moment later anyway.)
"""

import logging
import math
import time

from django.conf import settings
from django.db import connection, transaction

from .models import RateCounter

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60


def charge(user_id: int, cost: int = 1) -> int | None:
    """Count `cost` requests against a person (the owner of the key the request used). None if they
    are within their limit, else the number of seconds until the window ends, which is what
    `Retry-After` should say (at least 1).

    None as well when the count cannot be made (see the note at the top): the request goes ahead."""
    limit = settings.MCP_RATE_LIMIT_PER_MINUTE
    if limit <= 0 or cost <= 0:
        return None
    now = time.time()
    window = int(now // WINDOW_SECONDS)
    try:
        count = _count(f"user:{user_id}", window, cost)
    except Exception as exc:  # any database error has the same effect: the limit is not applied
        logger.warning(
            "MCP rate limit not applied, the count could not be made: user=%s error=%s",
            user_id,
            type(exc).__name__,
        )
        return None
    if count <= limit:
        return None
    return _wait(window, now)


def charge_shared(bucket: str, limit: int) -> int | None:
    """Count one request against a limit that everybody shares (the open registration endpoint of
    the OAuth sign-in has no signed-in person to count against). None if it is within `limit` a
    minute, else the seconds to wait. The same as `charge`: shared by every instance, a backstop,
    and it fails open."""
    now = time.time()
    window = int(now // WINDOW_SECONDS)
    try:
        count = _count(f"shared:{bucket}", window, 1)
    except Exception as exc:
        logger.warning(
            "MCP rate limit not applied, the count could not be made: bucket=%s error=%s",
            bucket,
            type(exc).__name__,
        )
        return None
    if count <= limit:
        return None
    return _wait(window, now)


def _wait(window: int, now: float) -> int:
    return max(1, math.ceil((window + 1) * WINDOW_SECONDS - now))


def _count(key: str, window: int, cost: int) -> int:
    """Add `cost` to the limit's count for `window` and return the new count, in one statement.

    A row from an earlier window starts again at `cost`; a row for this window (or, if clocks differ
    between instances, a later one) is added to. The new row values are all computed from the old
    ones by the database, under the row lock the statement takes, so concurrent callers each get a
    distinct count."""
    table = connection.ops.quote_name(RateCounter._meta.db_table)
    sql = f"""
        INSERT INTO {table} ("key", "bucket", "hits") VALUES (%s, %s, %s)
        ON CONFLICT ("key") DO UPDATE SET
            "hits" = CASE WHEN EXCLUDED."bucket" > {table}."bucket"
                          THEN EXCLUDED."hits" ELSE {table}."hits" + EXCLUDED."hits" END,
            "bucket" = GREATEST({table}."bucket", EXCLUDED."bucket")
        RETURNING "hits"
    """  # noqa: S608  (the table name is ours; the values are parameters)
    # In autocommit the statement is its own transaction. Inside one, a failure must not leave the
    # caller's transaction aborted, so it gets a savepoint.
    if connection.in_atomic_block:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, [key, window, cost])
            return cursor.fetchone()[0]
    with connection.cursor() as cursor:
        cursor.execute(sql, [key, window, cost])
        return cursor.fetchone()[0]
