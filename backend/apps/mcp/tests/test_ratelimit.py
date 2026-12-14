"""The request limit's count: what one charge does to the table, window by window.

The tests here run in the usual rolled-back transaction. What the count does to *other*
connections (committed at once, no lock held for the rest of a request, exact under concurrency) is
shown with real connections in `test_ratelimit_transactions.py`.
"""

from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.mcp import jobs, ratelimit
from apps.mcp.models import RateCounter
from apps.notifications.jobs import REGISTRY

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def limit(settings):
    settings.MCP_RATE_LIMIT_PER_MINUTE = 3


def hits(key):
    return RateCounter.objects.get(key=key).hits


@freeze_time("2026-12-12 12:00:20")
class TestCharge:
    def test_calls_within_the_limit_are_free_and_the_next_is_told_to_wait_for_the_window_end(self):
        assert [ratelimit.charge(1) for _ in range(3)] == [None, None, None]
        assert ratelimit.charge(1) == 40  # the window ends at 12:01:00

    def test_a_batch_costs_one_per_message(self):
        assert ratelimit.charge(1, 3) is None
        assert ratelimit.charge(1) == 40

    def test_people_count_separately(self):
        for _ in range(3):
            ratelimit.charge(1)
        assert ratelimit.charge(1) is not None
        assert ratelimit.charge(2) is None

    def test_a_new_window_starts_again_in_the_same_row(self):
        for _ in range(4):
            ratelimit.charge(1)
        assert hits("user:1") == 4
        with freeze_time("2026-12-12 12:01:00"):
            assert ratelimit.charge(1) is None
            assert hits("user:1") == 1
        assert RateCounter.objects.filter(key="user:1").count() == 1  # never a row per window

    def test_a_clock_that_is_a_little_behind_is_counted_into_the_newer_window(self):
        """Instances do not agree on the time to the second. A charge from a window that has
        already been left counts against the current one rather than resetting it."""
        with freeze_time("2026-12-12 12:01:05"):
            for _ in range(3):
                ratelimit.charge(1)
        assert ratelimit.charge(1) is not None  # 12:00:20 is the older window
        assert hits("user:1") == 4

    def test_a_refused_call_still_counts(self):
        for _ in range(6):
            ratelimit.charge(1)
        assert hits("user:1") == 6

    def test_a_limit_of_zero_counts_nothing(self, settings):
        settings.MCP_RATE_LIMIT_PER_MINUTE = 0
        assert ratelimit.charge(1) is None
        assert not RateCounter.objects.exists()

    def test_a_cost_of_nothing_counts_nothing(self):
        assert ratelimit.charge(1, 0) is None
        assert not RateCounter.objects.exists()

    def test_the_shared_limit_is_one_count_for_everybody(self):
        assert [ratelimit.charge_shared("registration", 2) for _ in range(2)] == [None, None]
        assert ratelimit.charge_shared("registration", 2) == 40
        assert ratelimit.charge_shared("something-else", 2) is None
        assert hits("shared:registration") == 3

    def test_a_person_and_a_shared_bucket_never_share_a_row(self):
        ratelimit.charge(7)
        ratelimit.charge_shared("7", 10)
        assert set(RateCounter.objects.values_list("key", flat=True)) == {"user:7", "shared:7"}

    def test_the_counter_lives_in_the_database_not_in_the_process(self):
        """What makes it shared: another process reading the table sees the count."""
        ratelimit.charge(1)
        ratelimit.charge(1)
        assert RateCounter.objects.get(key="user:1").hits == 2


class TestHousekeeping:
    def test_it_is_registered_to_run_daily(self):
        assert REGISTRY["housekeeping-rate-limits"].every == timedelta(days=1)

    @freeze_time("2026-12-15 12:00:00")
    def test_counters_untouched_for_a_day_go_and_recent_ones_stay(self):
        now = timezone.now()
        window = int(now.timestamp() // ratelimit.WINDOW_SECONDS)
        RateCounter.objects.create(key="user:1", bucket=window - 24 * 60 - 1, hits=5)
        RateCounter.objects.create(key="user:2", bucket=window - 24 * 60, hits=5)
        RateCounter.objects.create(key="user:3", bucket=window, hits=5)
        jobs.delete_stale_counters(now)
        assert set(RateCounter.objects.values_list("key", flat=True)) == {"user:2", "user:3"}
        jobs.delete_stale_counters(now)  # idempotent
        assert RateCounter.objects.count() == 2
