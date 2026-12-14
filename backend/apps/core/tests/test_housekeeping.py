"""The batch deleter and the session housekeeping job."""

from datetime import timedelta

import pytest
from django.contrib.sessions.models import Session
from django.db.models import QuerySet
from django.utils import timezone
from freezegun import freeze_time

from apps.core import jobs
from apps.core.housekeeping import delete_in_batches
from apps.notifications.jobs import REGISTRY

pytestmark = pytest.mark.django_db


def make_sessions(count, *, expires, prefix="s"):
    Session.objects.bulk_create(
        [
            Session(session_key=f"{prefix}{i:05d}", session_data="x", expire_date=expires)
            for i in range(count)
        ]
    )


class TestDeleteInBatches:
    def test_it_deletes_what_matches_and_nothing_else(self):
        now = timezone.now()
        make_sessions(5, expires=now - timedelta(hours=1), prefix="old")
        make_sessions(3, expires=now + timedelta(hours=1), prefix="new")
        removed = delete_in_batches(Session.objects.filter(expire_date__lt=now), batch_size=2)
        assert removed == 5
        assert set(Session.objects.values_list("session_key", flat=True)) == {
            "new00000",
            "new00001",
            "new00002",
        }

    def test_it_stops_after_the_most_batches_and_leaves_the_rest_for_next_time(self):
        now = timezone.now()
        make_sessions(10, expires=now - timedelta(hours=1))
        stale = Session.objects.filter(expire_date__lt=now)
        assert delete_in_batches(stale, batch_size=3, max_batches=2) == 6
        assert Session.objects.count() == 4
        assert delete_in_batches(stale, batch_size=3, max_batches=2) == 4  # and the next run
        assert Session.objects.count() == 0

    def test_a_row_that_stopped_matching_is_not_deleted(self, monkeypatch):
        """The filter is applied again when a batch is deleted: a session extended between choosing
        it and deleting it stays."""
        now = timezone.now()
        make_sessions(3, expires=now - timedelta(hours=1))
        real_delete = QuerySet.delete

        def extend_one_then_delete(self):
            Session.objects.filter(session_key="s00001").update(
                expire_date=now + timedelta(hours=1)
            )
            return real_delete(self)

        monkeypatch.setattr(QuerySet, "delete", extend_one_then_delete)
        assert delete_in_batches(Session.objects.filter(expire_date__lt=now)) == 2
        assert list(Session.objects.values_list("session_key", flat=True)) == ["s00001"]

    def test_it_is_safe_to_run_again(self):
        now = timezone.now()
        make_sessions(2, expires=now - timedelta(hours=1))
        stale = Session.objects.filter(expire_date__lt=now)
        assert delete_in_batches(stale) == 2
        assert delete_in_batches(stale) == 0


class TestSessionJob:
    def test_it_is_registered_to_run_daily(self):
        assert REGISTRY["housekeeping-sessions"].every == timedelta(days=1)

    @freeze_time("2026-12-15 12:00:00")
    def test_expired_sessions_go_and_live_ones_stay(self):
        now = timezone.now()
        make_sessions(2, expires=now - timedelta(seconds=1), prefix="gone")
        make_sessions(2, expires=now + timedelta(seconds=1), prefix="kept")
        jobs.delete_expired_sessions(now)
        assert sorted(Session.objects.values_list("session_key", flat=True)) == [
            "kept00000",
            "kept00001",
        ]

    @freeze_time("2026-12-15 12:00:00")
    def test_running_twice_is_the_same_as_once(self):
        now = timezone.now()
        make_sessions(3, expires=now - timedelta(days=2))
        jobs.delete_expired_sessions(now)
        jobs.delete_expired_sessions(now)
        assert Session.objects.count() == 0
