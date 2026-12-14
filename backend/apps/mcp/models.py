from django.db import models


class RateCounter(models.Model):
    """How many requests one limit has counted in its current one-minute window.

    One row per limit (a person's MCP allowance, or a shared bucket such as OAuth registration), not
    one per window: `ratelimit.py` moves a row to a new window in place, so the table never holds
    more rows than there are limits and old windows leave nothing behind. It is shared by every
    instance of the API, which is the point: a count in a process's own memory is forgotten when
    Cloud Run scales to zero and counts each instance separately. Written only by `ratelimit.py`,
    with one atomic statement; nothing reads it but that statement."""

    key = models.CharField(max_length=80, primary_key=True)
    # The window the count is for: the Unix time divided by the window length.
    bucket = models.BigIntegerField()
    hits = models.BigIntegerField()

    def __str__(self) -> str:
        return f"{self.key}: {self.hits} in window {self.bucket}"
