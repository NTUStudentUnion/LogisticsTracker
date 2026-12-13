"""A per-person request limit for the MCP endpoint, kept in Django's cache.

An assistant in a loop can call a tool thousands of times a minute, and every call costs database
work, so each person gets `MCP_RATE_LIMIT_PER_MINUTE` requests a minute (a batch costs one per
message). The count is a fixed 60-second window in the cache, so it is a handful of cache operations
per request, with no table and no lock.

It counts per *person*, the owner of the key, not per key. A key acts as its owner and a person may
hold ten of them, so a per-key count would give someone with ten keys ten allowances, and a hijacked
or looping assistant could simply be handed more keys. All of a person's keys share the one
allowance; two people never share one.

It is a backstop, not an exact meter, and it says so here so nobody builds on more than it gives:

- The default cache is each process's own memory, so with several API workers (the production image
  runs three) a person can make up to that many times the limit, and a restart forgets the counts.
- A fixed window lets a client use the limit at the end of one minute and again at the start of the
  next, so a burst of twice the limit is possible across the boundary.
- A refused request still counts, so a client that keeps hammering stays refused.

Pointing `CACHES` at a shared cache (Redis, Memcached) makes it exact across workers; nothing else
here needs to change.

**It fails open.** If the cache cannot be reached (a shared cache that is down, say), the request is
let through and a warning is logged, rather than answering every call with an error: the limit is a
backstop against a looping assistant, and a backstop must not be what takes the feature down. The
keys' own permissions, the body bounds and the database still hold while it is out. The warning
names the kind of failure and the person's id, never anything a client sent.
"""

import logging
import math
import time

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60


def charge(user_id: int, cost: int = 1) -> int | None:
    """Count `cost` requests against a person (the owner of the key the request used). None if they
    are within their limit, else the number of seconds until the window ends, which is what
    `Retry-After` should say (at least 1).

    None as well when the cache is unavailable (see the note at the top): the request goes ahead."""
    limit = settings.MCP_RATE_LIMIT_PER_MINUTE
    if limit <= 0 or cost <= 0:
        return None
    now = time.time()
    window = int(now // WINDOW_SECONDS)
    try:
        count = _count(f"mcp:rate:user:{user_id}:{window}", cost)
    except Exception as exc:  # every cache backend raises its own errors; the effect is the same
        logger.warning(
            "MCP rate limit not applied, the cache is unavailable: user=%s error=%s",
            user_id,
            type(exc).__name__,
        )
        return None
    if count <= limit:
        return None
    return max(1, math.ceil((window + 1) * WINDOW_SECONDS - now))


def charge_shared(bucket: str, limit: int) -> int | None:
    """Count one request against a limit that everybody shares (the open registration endpoint of
    the OAuth sign-in has no signed-in person to count against). None if it is within `limit` a
    minute, else the seconds to wait. The same backstop as `charge`: per process, and it fails
    open."""
    now = time.time()
    window = int(now // WINDOW_SECONDS)
    try:
        count = _count(f"mcp:rate:shared:{bucket}:{window}", 1)
    except Exception as exc:
        logger.warning(
            "MCP rate limit not applied, the cache is unavailable: bucket=%s error=%s",
            bucket,
            type(exc).__name__,
        )
        return None
    if count <= limit:
        return None
    return max(1, math.ceil((window + 1) * WINDOW_SECONDS - now))


def _count(key: str, cost: int) -> int:
    """Add `cost` to the window's counter and return the new count."""
    # `add` only creates the counter; the timeout outlives the window a little so a request at the
    # very end of one cannot find its counter gone between the two calls below.
    cache.add(key, 0, timeout=WINDOW_SECONDS + 5)
    try:
        return cache.incr(key, cost)
    except ValueError:  # it expired between the add and the incr
        cache.set(key, cost, timeout=WINDOW_SECONDS + 5)
        return cost
