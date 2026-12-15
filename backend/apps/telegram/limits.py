"""Request limits for the Telegram side, counted in PostgreSQL like the MCP endpoint's.

The counter is `apps.mcp.ratelimit`'s (one atomic statement, shared by every instance, failing open
because it is a backstop); this only gives it windows of other lengths and names for the limits
here. A window is `window_seconds` long and the count is the server's clock.
"""

import logging
import math
import time

from apps.mcp import ratelimit

logger = logging.getLogger(__name__)


def charge(key: str, limit: int, *, window_seconds: int = 60, cost: int = 1) -> int | None:
    """Count `cost` against `key`. None when it is within `limit` for the window, else the seconds
    to wait. `limit <= 0` means no limit. Fails open if the count cannot be made."""
    if limit <= 0:
        return None
    now = time.time()
    window = int(now // window_seconds)
    try:
        count = ratelimit._count(f"telegram:{key}", window, cost)
    except Exception as exc:
        logger.warning("Telegram limit not applied, the count failed: %s", type(exc).__name__)
        return None
    if count <= limit:
        return None
    return max(1, math.ceil((window + 1) * window_seconds - now))
