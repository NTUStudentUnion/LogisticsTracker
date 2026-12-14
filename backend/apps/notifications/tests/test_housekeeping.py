"""Housekeeping of the email outbox: what is deleted, when, and what must survive."""

from datetime import timedelta
from functools import partial

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.notifications import housekeeping
from apps.notifications.jobs import REGISTRY
from apps.notifications.models import EmailMessage

pytestmark = pytest.mark.django_db

NOW = "2026-12-15 12:00:00"
Status = EmailMessage.Status


def queue(status, age_days, *, key=None):
    """An outbox row of `status` that was queued `age_days` days before the frozen 'now'."""
    with freeze_time(timezone.now() - timedelta(days=age_days)):
        return EmailMessage.objects.create(
            to_email="p@example.org",
            subject="Subject",
            body_text="The reason someone typed",
            body_html="<p>The reason someone typed</p>",
            event="loan.approved",
            status=status,
            dedupe_key=key,
        )


def run():
    housekeeping.delete_old_email(timezone.now())


def left():
    return set(EmailMessage.objects.values_list("pk", flat=True))


@freeze_time(NOW)
class TestEmailHousekeeping:
    def test_it_is_registered_to_run_daily(self):
        assert REGISTRY["housekeeping-email"].every == timedelta(days=1)

    def test_delivered_mail_goes_after_its_retention_and_not_before(self):
        old = queue(Status.SENT, 121)
        edge = queue(Status.SENT, 120)  # exactly 120 days old is not yet past it
        recent = queue(Status.SENT, 5)
        run()
        assert left() == {edge.pk, recent.pk}
        assert old.pk not in left()

    def test_cancelled_mail_is_kept_as_long_as_delivered_mail(self):
        old = queue(Status.CANCELLED, 130)
        fresh = queue(Status.CANCELLED, 100)
        run()
        assert left() == {fresh.pk}
        assert old.pk not in left()

    def test_failed_mail_is_kept_longer_than_delivered_mail(self):
        failed_150 = queue(Status.FAILED, 150)
        failed_181 = queue(Status.FAILED, 181)
        sent_150 = queue(Status.SENT, 150)
        run()
        assert left() == {failed_150.pk}
        assert failed_181.pk not in left() and sent_150.pk not in left()

    def test_mail_that_is_still_pending_is_never_deleted_however_old(self):
        pending = queue(Status.PENDING, 400)
        run()
        assert left() == {pending.pk}

    def test_retention_is_counted_from_when_it_was_queued_not_from_a_late_retry(self):
        message = queue(Status.SENT, 200)
        EmailMessage.objects.filter(pk=message.pk).update(sent_at=timezone.now())
        run()
        assert left() == set()

    def test_the_reminder_that_stopped_a_repeat_outlives_the_longest_reminder_window(self):
        """A reminder is kept from going out twice by the dedupe key of the one already sent. The
        longest window an administrator can set is 90 days (storage reminders), so a sent
        reminder is still there after that."""
        assert timedelta(days=90) < housekeeping.DELIVERED_RETENTION
        reminder = queue(Status.SENT, 100, key="storage-removal:1:2027-01-01:soon")
        run()
        assert left() == {reminder.pk}

    def test_running_it_again_changes_nothing(self):
        queue(Status.SENT, 200)
        keep = queue(Status.SENT, 1)
        run()
        run()
        assert left() == {keep.pk}

    def test_one_run_deletes_a_bounded_number_and_the_rest_goes_next_time(self, monkeypatch):
        small = partial(housekeeping.delete_in_batches, batch_size=2, max_batches=2)
        monkeypatch.setattr(housekeeping, "delete_in_batches", small)
        for _ in range(7):
            queue(Status.SENT, 200)
        run()
        assert EmailMessage.objects.count() == 3
        run()
        assert EmailMessage.objects.count() == 0
