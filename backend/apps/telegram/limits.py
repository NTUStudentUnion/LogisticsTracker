"""Request limits for the Telegram side, counted in PostgreSQL like the MCP endpoint's.

The counter is `apps.mcp.ratelimit`'s (one atomic statement, shared by every instance, failing open
because it is a backstop); this only gives it windows of other lengths and names for the limits
here. A window is `window_seconds` long and the count is the server's clock.

**The row's `bucket` is always in minutes** (the start of the window, as a number of minutes since
the epoch), whatever the window's length. The daily job that tidies the counters
(`apps.mcp.jobs.delete_stale_counters`) reads every row's bucket as a minute, and a bucket counted
in ten- or fifteen-minute windows is a far smaller number that it would take for ancient and
delete while the window was still live, resetting the limit on guessing codes. Windows are
therefore whole minutes.
"""

import logging
import math
import time

from apps.mcp import ratelimit

logger = logging.getLogger(__name__)

MINUTE = 60


def charge(key: str, limit: int, *, window_seconds: int = MINUTE, cost: int = 1) -> int | None:
    """Count `cost` against `key`. None when it is within `limit` for the window, else the seconds
    to wait. `limit <= 0` means no limit. Fails open if the count cannot be made."""
    if limit <= 0:
        return None
    if window_seconds < MINUTE or window_seconds % MINUTE:
        raise ValueError("a limit's window is a whole number of minutes")
    now = time.time()
    windows = int(now // window_seconds)
    start = windows * (window_seconds // MINUTE)  # the window's start, in minutes
    try:
        count = ratelimit._count(f"telegram:{key}", start, cost)
    except Exception as exc:
        logger.warning("Telegram limit not applied, the count failed: %s", type(exc).__name__)
        return None
    if count <= limit:
        return None
    return max(1, math.ceil((windows + 1) * window_seconds - now))
