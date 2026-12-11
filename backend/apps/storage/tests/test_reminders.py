"""Removal reminders for items a committee still has in the store room."""

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from apps.notifications.models import EmailMessage
from apps.storage.jobs import send_removal_reminders

CONTACT = "wendy.contact@example.com"
ENTRIES = "/api/v1/storage/entries/"


@pytest.fixture
def at():
    """A local time on `today + days`, after the default reminder hour (09:00)."""

    def _at(days: int = 0, hour: int = 10) -> datetime:
        day = timezone.localdate() + timedelta(days=days)
        return timezone.make_aware(datetime.combine(day, time(hour)))

    return _at


def reminders():
    return sorted(
        EmailMessage.objects.filter(event="storage.removal_reminder").values_list(
            "to_email", flat=True
        )
    )


@pytest.mark.django_db
def test_reminder_goes_out_once_inside_the_window(put_in, at, today):
    put_in(qty=4, remove_by=str(today + timedelta(days=5)))  # window is 7 days
    for hour in (9, 10, 15):
        send_removal_reminders(at(hour=hour))
    assert reminders() == [CONTACT]  # the walk-in recorder is OSC staff, not the owner
    assert "within 5 day(s)" in EmailMessage.objects.get(event="storage.removal_reminder").subject


@pytest.mark.django_db
def test_nothing_before_the_reminder_hour_or_outside_the_window(put_in, at, today):
    put_in(qty=4, remove_by=str(today + timedelta(days=5)))
    put_in(qty=1, name="Banner", remove_by=str(today + timedelta(days=20)))
    send_removal_reminders(at(hour=8))
    assert reminders() == []
    send_removal_reminders(at(hour=9))
    assert len(reminders()) == 1  # the banner is 20 days away


@pytest.mark.django_db
def test_no_removal_date_means_no_reminder(put_in, at):
    put_in(qty=4, remove_by=None)
    send_removal_reminders(at())
    assert reminders() == []


@pytest.mark.django_db
def test_due_today_then_overdue_every_few_days(put_in, at, today):
    put_in(qty=2, remove_by=str(today))
    send_removal_reminders(at())
    assert "today" in EmailMessage.objects.get(event="storage.removal_reminder").subject
    send_removal_reminders(at(days=1))
    assert len(reminders()) == 2  # first overdue day
    send_removal_reminders(at(days=2))
    send_removal_reminders(at(days=3))
    assert len(reminders()) == 2  # repeat period (3 days) has not passed
    send_removal_reminders(at(days=4))
    assert len(reminders()) == 3
    assert "past its removal date" in EmailMessage.objects.order_by("id").last().subject


@pytest.mark.django_db
def test_no_reminder_once_everything_has_been_taken_out(
    member, staff, payload, api_client, put_in, at, today
):
    put_in(qty=2, remove_by=str(today + timedelta(days=1)))
    out = api_client(member).post(ENTRIES, payload(direction="took_out", qty=2, remove_by=None))
    api_client(staff).post(f"{ENTRIES}{out.json()['id']}/complete/", {})
    send_removal_reminders(at())
    assert reminders() == []


@pytest.mark.django_db
def test_requesters_in_the_committee_are_reminded_too(
    member, staff, payload, api_client, at, today
):
    created = (
        api_client(member).post(ENTRIES, payload(remove_by=str(today + timedelta(days=2)))).json()
    )
    api_client(staff).post(f"{ENTRIES}{created['id']}/complete/", {})
    send_removal_reminders(at())
    assert reminders() == sorted([CONTACT, "member@example.com"])


@pytest.mark.django_db
def test_the_job_is_registered_with_the_scheduler():
    from apps.notifications.jobs import REGISTRY

    assert "storage-reminders" in REGISTRY
