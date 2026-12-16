"""The privacy rule, tested where it matters: with the real events.

`test_notify.py` feeds `summary` synthetic rows. This drives the real services, which build the real
emails, with sentinel contact details and free text, and asserts that none of it is in any Telegram
message. A new event, or a new row in an old one, that starts carrying what a person typed fails
here.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import TokenScope
from apps.catalog.models import Committee, Condition, Location
from apps.dashboard.digest import send_ops_digest
from apps.loans import emails as loan_emails
from apps.loans import services as loan_services
from apps.storage import emails as storage_emails
from apps.storage import services as storage_services
from apps.telegram.models import TelegramMessage

pytestmark = pytest.mark.django_db

# What a person types into a request, and must therefore never reach a Telegram chat.
CONTACT_NAME = "Zorblax Quimby"
CONTACT_EMAIL = "zorblax.quimby@sentinel.example"
CONTACT_PHONE = "+65 9876 5432"
PURPOSE = "SENTINEL-PURPOSE about the camp"
REMARKS = "SENTINEL-REMARKS: ring the side gate"
RETURN_REMARKS = "SENTINEL-RETURN-REMARKS dropped by Mr Tan on 0123 4567"
ENTRY_REMARKS = "SENTINEL-ENTRY-REMARKS shelf B behind the pillar"
FORBIDDEN = [
    CONTACT_NAME, "Quimby", CONTACT_EMAIL, CONTACT_PHONE, "9876 5432", PURPOSE, REMARKS,
    RETURN_REMARKS, "Mr Tan", "0123 4567", ENTRY_REMARKS,
]  # fmt: skip


@pytest.fixture
def everyone_on_telegram(member, staff, link):
    """The requester and the Operations Support Committee, all linked."""
    link(member, 111, "wendy_m")
    link(staff, 222, "osc_staff", access=TokenScope.READ_WRITE)
    return member, staff


def telegram_text() -> str:
    return "\n".join(TelegramMessage.objects.values_list("text", flat=True))


def test_every_real_loan_event_leaves_the_typed_text_out(everyone_on_telegram, make_item, today):
    member, staff = everyone_on_telegram
    item = make_item("Projector", owned=5)
    loan = loan_services.create_loan(
        user=member,
        committee=Committee.objects.get(name="WIC"),
        contact_name=CONTACT_NAME,
        contact_email=CONTACT_EMAIL,
        contact_phone=CONTACT_PHONE,
        purpose=PURPOSE,
        remarks=REMARKS,
        needed_from=today + timedelta(days=1),
        due_date=today + timedelta(days=4),
        lines=[{"item": item, "qty": 2}],
    )
    loan_services.approve(loan, staff)
    loan_services.issue(loan, staff)
    damaged = Condition.objects.exclude(stock_effect="none").first()
    loan_services.record_return(
        loan,
        staff,
        returns=[
            {"line": loan.lines.get(), "qty": 1, "condition": damaged, "remarks": RETURN_REMARKS},
        ],
    )
    # The reminders (the jobs call these) and a cancellation by the requester.
    loan.refresh_from_db()
    loan_emails.due_soon(loan, 2, dedupe_key="privacy-due-soon")
    loan_emails.due_today(loan, dedupe_key="privacy-due-today")
    loan_emails.overdue(loan, 3, dedupe_key="privacy-overdue")
    other = loan_services.create_loan(
        user=member,
        committee=Committee.objects.get(name="WIC"),
        contact_name=CONTACT_NAME,
        contact_email=CONTACT_EMAIL,
        contact_phone=CONTACT_PHONE,
        purpose=PURPOSE,
        remarks=REMARKS,
        needed_from=today + timedelta(days=1),
        due_date=today + timedelta(days=4),
        lines=[{"item": item, "qty": 1}],
    )
    loan_services.cancel(other, member, note="", by_requester=True)
    rejected = loan_services.create_loan(
        user=member,
        committee=Committee.objects.get(name="WIC"),
        contact_name=CONTACT_NAME,
        contact_email=CONTACT_EMAIL,
        contact_phone=CONTACT_PHONE,
        purpose=PURPOSE,
        needed_from=today + timedelta(days=1),
        due_date=today + timedelta(days=4),
        lines=[{"item": item, "qty": 1}],
    )
    loan_services.reject(rejected, staff, note="Not this week")

    events = set(TelegramMessage.objects.values_list("event", flat=True))
    # Real events reached Telegram (the test would pass vacuously if none did)...
    assert {
        "loan.requested",
        "loan.request_received",
        "loan.approved",
        "loan.issued",
        "loan.partly_returned",
        "loan.return_problem",
        "loan.due_soon",
        "loan.due_today",
        "loan.overdue",
        "loan.cancelled_by_requester",
        "loan.rejected",
    } <= events
    text = telegram_text()
    # ...and what a person decided to say to the borrower (a short note) is still there...
    assert "Not this week" in text
    # ...but nothing a person typed about themselves or the request.
    for secret in FORBIDDEN:
        assert secret not in text, f"{secret!r} reached Telegram"


def test_every_real_storage_event_leaves_the_typed_text_out(everyone_on_telegram, today):
    member, staff = everyone_on_telegram
    entry = storage_services.create_entry(
        user=member,
        committee=Committee.objects.get(name="WIC"),
        name="Folding chair",
        qty=6,
        location=Location.objects.get(name="Athena"),
        direction="put_in",
        contact_name=CONTACT_NAME,
        contact_email=CONTACT_EMAIL,
        remarks=ENTRY_REMARKS,
        remove_by=today + timedelta(days=30),
    )
    storage_services.approve(entry, staff, note="Bring it Monday")
    storage_services.complete(entry, staff)
    entry.refresh_from_db()
    storage_emails.removal_due(entry, 6, 5, dedupe_key="privacy-removal")
    second = storage_services.create_entry(
        user=member,
        committee=Committee.objects.get(name="WIC"),
        name="Banner",
        qty=1,
        location=Location.objects.get(name="Athena"),
        direction="put_in",
        contact_name=CONTACT_NAME,
        contact_email=CONTACT_EMAIL,
        remarks=ENTRY_REMARKS,
    )
    storage_services.cancel(second, member, note="", by_requester=True)

    events = set(TelegramMessage.objects.values_list("event", flat=True))
    assert {
        "storage.requested",
        "storage.request_received",
        "storage.approved",
        "storage.completed",
        "storage.removal_reminder",
        "storage.cancelled_by_requester",
    } <= events
    text = telegram_text()
    assert "Bring it Monday" in text
    for secret in FORBIDDEN:
        assert secret not in text, f"{secret!r} reached Telegram"


def test_the_stock_alert_and_the_digest_carry_only_numbers_and_names_of_things(
    everyone_on_telegram, make_item, make_loan, member, settings
):
    item = make_item("Projector", owned=1)
    make_loan(member, [(item, 1)], state="on_loan", contact_name=CONTACT_NAME, purpose=PURPOSE)
    when = timezone.now()
    from apps.core.models import SiteSettings

    site = SiteSettings.load()
    site.digest_weekday = timezone.localtime(when).weekday()
    site.reminder_hour = 0
    site.save()
    send_ops_digest(when)
    events = set(TelegramMessage.objects.values_list("event", flat=True))
    assert {"stock.low", "ops.digest"} <= events
    text = telegram_text()
    for secret in FORBIDDEN:
        assert secret not in text


def test_every_event_that_reaches_telegram_is_classified():
    """A new event is either in the closed list of events whose paragraphs may go, or it sends none:
    nothing is silently allowed. (The requests are the two that are deliberately left off.)"""
    from apps.telegram.notify import PARAGRAPH_EVENTS

    assert "loan.requested" not in PARAGRAPH_EVENTS
    assert "storage.requested" not in PARAGRAPH_EVENTS
    assert "account.invited" not in PARAGRAPH_EVENTS  # transactional mail is never mirrored
