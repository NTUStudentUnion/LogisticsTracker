from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from apps.core.models import SiteSettings
from apps.dashboard.digest import send_ops_digest
from apps.notifications.models import EmailMessage


@pytest.fixture
def digest_day(today):
    """Make today the configured digest weekday, and return a helper for a time on it."""
    site = SiteSettings.load()
    site.digest_weekday = today.weekday()
    site.save()

    def _at(days: int = 0, hour: int = 10) -> datetime:
        return timezone.make_aware(datetime.combine(today + timedelta(days=days), time(hour)))

    return _at


def digests():
    return EmailMessage.objects.filter(event="ops.digest")


@pytest.mark.django_db
def test_digest_goes_to_ops_once_a_week_with_the_overdue_loans(
    staff, make_loan, digest_day, make_user
):
    make_user("other.ops@example.com", role="OSC Manager", committees=["OSC"])
    loan = make_loan("ITC", "overdue")
    make_loan("WIC", "requested")
    for hour in (9, 10, 17):
        send_ops_digest(digest_day(hour=hour))
    assert sorted(digests().values_list("to_email", flat=True)) == [
        "other.ops@example.com",
        "staff@example.com",
    ]
    message = digests().first()
    assert loan.reference in message.body_text and "ITC" in message.body_text
    assert "Loan requests waiting" in message.body_text


@pytest.mark.django_db
def test_digest_repeats_the_following_week(staff, make_loan, digest_day):
    make_loan("ITC", "overdue")
    send_ops_digest(digest_day())
    send_ops_digest(digest_day(days=7))
    assert digests().count() == 2  # one per week, one recipient


@pytest.mark.django_db
def test_digest_waits_for_the_weekday_and_the_hour(staff, make_loan, digest_day):
    make_loan("ITC", "overdue")
    send_ops_digest(digest_day(hour=8))  # before the reminder hour
    send_ops_digest(digest_day(days=1))  # the wrong weekday
    assert digests().count() == 0


@pytest.mark.django_db
def test_a_quiet_week_sends_nothing(staff, seeded, digest_day):
    send_ops_digest(digest_day())
    assert digests().count() == 0


@pytest.mark.django_db
def test_users_can_opt_out_of_the_digest(staff, make_loan, digest_day, api_client):
    make_loan("ITC", "overdue")
    response = api_client(staff).put(
        "/api/v1/me/notifications/", {"preferences": {"ops_digest": False}}, format="json"
    )
    assert response.status_code == 200, response.json()
    send_ops_digest(digest_day())
    assert digests().count() == 0


@pytest.mark.django_db
def test_the_job_is_registered_with_the_scheduler():
    from apps.notifications.jobs import REGISTRY

    assert "ops-digest" in REGISTRY
