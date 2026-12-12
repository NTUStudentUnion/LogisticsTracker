"""A per-key request limit for the MCP endpoint, kept in Django's cache.

An assistant in a loop can call a tool thousands of times a minute, and every call costs database
work, so each access key gets `MCP_RATE_LIMIT_PER_MINUTE` requests a minute (a batch costs one per
message). The count is a fixed 60-second window in the cache, so it is a handful of cache operations
per request, with no table and no lock.

It is a backstop, not an exact meter, and it says so here so nobody builds on more than it gives:

- The default cache is each process's own memory, so with several API workers (the production image
  runs three) a key can make up to that many times the limit, and a restart forgets the counts.
- A fixed window lets a client use the limit at the end of one minute and again at the start of the
  next, so a burst of twice the limit is possible across the boundary.
- A refused request still counts, so a client that keeps hammering stays refused.

Pointing `CACHES` at a shared cache (Redis, Memcached) makes it exact across workers; nothing else
here needs to change.
"""

import math
import time

from django.conf import settings
from django.core.cache import cache

WINDOW_SECONDS = 60


def charge(token_id: int, cost: int = 1) -> int | None:
    """Count `cost` requests against the key. None if it is within its limit, else the number of
    seconds until the window ends, which is what `Retry-After` should say (at least 1)."""
    limit = settings.MCP_RATE_LIMIT_PER_MINUTE
    if limit <= 0 or cost <= 0:
        return None
    now = time.time()
    window = int(now // WINDOW_SECONDS)
    key = f"mcp:rate:{token_id}:{window}"
    # `add` only creates the counter; the timeout outlives the window a little so a request at the
    # very end of one cannot find its counter gone between the two calls below.
    cache.add(key, 0, timeout=WINDOW_SECONDS + 5)
    try:
        count = cache.incr(key, cost)
    except ValueError:  # it expired between the add and the incr
        cache.set(key, cost, timeout=WINDOW_SECONDS + 5)
        count = cost
    if count <= limit:
        return None
    return max(1, math.ceil((window + 1) * WINDOW_SECONDS - now))
