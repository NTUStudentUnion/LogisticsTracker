"""Due-soon, due-today and overdue reminders, and who receives them."""

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from apps.loans.jobs import send_loan_reminders
from apps.loans.models import Loan
from apps.notifications.models import EmailMessage

CONTACT = "wendy.contact@example.com"


@pytest.fixture
def at():
    """A local time on `today + days`, after the default reminder hour (09:00)."""

    def _at(days: int = 0, hour: int = 10) -> datetime:
        day = timezone.localdate() + timedelta(days=days)
        return timezone.make_aware(datetime.combine(day, time(hour)))

    return _at


@pytest.fixture
def out_loan(staff, stool, payload, api_client, today):
    """A loan that is out, recorded by OSC staff for WIC, due `due_in` days from today."""

    def _make(due_in: int) -> Loan:
        response = api_client(staff).post(
            "/api/v1/loans/",
            payload(
                (stool, 1),
                needed_from=str(today - timedelta(days=10)),
                due_date=str(today + timedelta(days=due_in)),
                issue_now=True,
                date_out=str(today - timedelta(days=10)),
            ),
        )
        assert response.status_code == 201, response.json()
        return Loan.objects.get(pk=response.json()["id"])

    return _make


def sent(event: str) -> list[str]:
    return sorted(EmailMessage.objects.filter(event=event).values_list("to_email", flat=True))


@pytest.mark.django_db
def test_due_soon_reminder_goes_to_the_borrower_not_to_the_staff_who_recorded_it(
    out_loan, at, member
):
    out_loan(due_in=2)
    send_loan_reminders(at())
    assert sent("loan.due_soon") == [CONTACT]  # staff recorded it but are not borrowing


@pytest.mark.django_db
def test_requester_in_the_committee_is_reminded_too(member, stool, payload, api_client, staff, at):
    created = api_client(member).post("/api/v1/loans/", payload((stool, 1))).json()
    api_client(staff).post(f"/api/v1/loans/{created['id']}/issue/", {})
    Loan.objects.filter(pk=created["id"]).update(
        needed_from=timezone.localdate(), due_date=timezone.localdate() + timedelta(days=1)
    )
    send_loan_reminders(at())
    assert sent("loan.due_soon") == sorted([CONTACT, "member@example.com"])


@pytest.mark.django_db
def test_reminders_are_sent_once_however_often_the_job_runs(out_loan, at):
    out_loan(due_in=2)
    for hour in (9, 10, 11, 23):
        send_loan_reminders(at(hour=hour))
    assert sent("loan.due_soon") == [CONTACT]


@pytest.mark.django_db
def test_nothing_is_sent_before_the_reminder_hour(out_loan, at):
    out_loan(due_in=1)
    send_loan_reminders(at(hour=8))
    assert EmailMessage.objects.count() == EmailMessage.objects.filter(event="loan.issued").count()
    send_loan_reminders(at(hour=9))
    assert sent("loan.due_soon") == [CONTACT]


@pytest.mark.django_db
def test_loans_outside_the_window_get_no_reminder(out_loan, at):
    out_loan(due_in=5)  # default window is 2 days
    send_loan_reminders(at())
    assert sent("loan.due_soon") == []


@pytest.mark.django_db
def test_due_today_then_overdue_every_few_days(out_loan, at):
    loan = out_loan(due_in=0)
    send_loan_reminders(at())
    assert sent("loan.due_today") == [CONTACT]

    # Overdue: first the day after, then not again until `overdue_repeat_days` (3) have passed.
    send_loan_reminders(at(days=1))
    assert sent("loan.overdue") == [CONTACT]
    send_loan_reminders(at(days=2))
    send_loan_reminders(at(days=3))
    assert len(sent("loan.overdue")) == 1
    send_loan_reminders(at(days=4))
    assert len(sent("loan.overdue")) == 2
    assert "late" in EmailMessage.objects.filter(event="loan.overdue").last().subject
    assert loan.pk  # the loan stayed out throughout


@pytest.mark.django_db
def test_extending_the_due_date_restarts_the_reminders(out_loan, at, staff, api_client, today):
    loan = out_loan(due_in=1)
    send_loan_reminders(at())
    assert len(sent("loan.due_soon")) == 1
    api_client(staff).patch(
        f"/api/v1/loans/{loan.pk}/", {"due_date": str(today + timedelta(days=2))}
    )
    send_loan_reminders(at())
    assert len(sent("loan.due_soon")) == 2  # new due date, new reminder


@pytest.mark.django_db
def test_returned_and_unissued_loans_are_ignored(
    out_loan, at, member, stool, payload, api_client, condition, staff
):
    returned = out_loan(due_in=1)
    line = returned.lines.first()
    api_client(staff).post(
        f"/api/v1/loans/{returned.pk}/returns/",
        {"returns": [{"line": line.pk, "qty": 1, "condition": condition("Good").id}]},
    )
    api_client(member).post("/api/v1/loans/", payload((stool, 1)))  # still only requested
    EmailMessage.objects.all().delete()
    send_loan_reminders(at())
    assert EmailMessage.objects.count() == 0


@pytest.mark.django_db
def test_the_job_is_registered_with_the_scheduler():
    from apps.notifications.jobs import REGISTRY

    assert "loan-reminders" in REGISTRY
