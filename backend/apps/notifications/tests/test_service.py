import re
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from apps.notifications import service
from apps.notifications.catalog import CATEGORIES, category_for
from apps.notifications.content import EmailContent
from apps.notifications.models import EmailMessage
from apps.notifications.transports import TransportError

CONTENT = EmailContent(
    subject="Your loan was approved",
    heading="Loan approved",
    paragraphs=["Collect it from the store room."],
    details=[("Item", "Stanchion x 4")],
    action_label="Open loan",
    action_url="http://localhost:5173/loans/1",
)


def queue(recipients, category="loan_updates", **kwargs):
    return service.send(category, recipients, CONTENT, event="loan.approved", **kwargs)


# --- Categories and preferences ----------------------------------------------------------------
def test_category_keys_are_unique_and_lookups_fail_loudly():
    assert len({c.key for c in CATEGORIES}) == len(CATEGORIES)
    with pytest.raises(KeyError):
        category_for("typo")


@pytest.mark.django_db
def test_members_are_offered_only_requester_categories(make_user):
    member = make_user("m@example.com")
    staff = make_user("s@example.com", role="OSC Staff")
    assert set(service.preference_map(member)) == {
        "loan_updates",
        "loan_reminders",
        "storage_updates",
        "storage_reminders",
    }
    assert {"ops_requests", "ops_alerts", "ops_digest"} <= set(service.preference_map(staff))


@pytest.mark.django_db
def test_preferences_default_on_and_can_be_switched_off(make_user):
    member = make_user("m@example.com")
    assert service.preference_map(member)["loan_reminders"] is True
    service.set_preferences(member, {"loan_reminders": False})
    assert service.preference_map(member)["loan_reminders"] is False
    service.set_preferences(member, {"loan_reminders": True})
    assert service.preference_map(member)["loan_reminders"] is True


@pytest.mark.django_db
def test_cannot_set_a_category_you_are_not_entitled_to(make_user):
    member = make_user("m@example.com")
    with pytest.raises(ValueError, match="ops_digest"):
        service.set_preferences(member, {"ops_digest": True})


# --- Recipients ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_recipients_are_deduplicated_and_linked_to_accounts(make_user):
    user = make_user("m@example.com")
    result = service.recipients_for(user, "M@Example.com", "outsider@example.org", None, "  ")
    assert [r.email for r in result] == ["m@example.com", "outsider@example.org"]
    assert result[0].user == user
    assert result[1].user is None


@pytest.mark.django_db
def test_inactive_users_receive_nothing(make_user):
    user = make_user("gone@example.com", is_active=False)
    assert service.recipients_for(user, "gone@example.com") == [
        service.Recipient(email="gone@example.com")
    ]


@pytest.mark.django_db
def test_ops_recipients_are_users_with_the_ops_permission(make_user):
    make_user("m@example.com")
    staff = make_user("s@example.com", role="OSC Staff")
    admin = make_user("a@example.com", role="Admin")
    assert {r.user for r in service.ops_recipients()} == {staff, admin}


# --- Queueing ------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_send_queues_one_rendered_row_per_recipient(make_user):
    user = make_user("m@example.com")
    created = queue(service.recipients_for(user, "outsider@example.org"), related=("loan", 7))
    assert len(created) == 2
    row = EmailMessage.objects.get(to_email="m@example.com")
    assert row.status == EmailMessage.Status.PENDING
    assert (row.category, row.event, row.related_type, row.related_id) == (
        "loan_updates",
        "loan.approved",
        "loan",
        7,
    )
    assert "Loan approved" in row.body_html and "Stanchion x 4" in row.body_text
    # Account holders can change preferences; outside contacts cannot.
    assert "notification settings" in row.body_html
    assert (
        "notification settings"
        not in EmailMessage.objects.get(to_email="outsider@example.org").body_html
    )


@pytest.mark.django_db
def test_mail_links_to_the_site_by_default(make_user):
    queue(service.recipients_for(make_user("m@example.com")))
    row = EmailMessage.objects.get()
    assert 'href="http://localhost:5173/loans/1"' in row.body_html
    assert "Open loan: http://localhost:5173/loans/1" in row.body_text
    # The banner travels inside the email, so the one image is named by Content-ID, not an address.
    assert re.findall(r'<img src="([^"]*)"', row.body_html) == ["cid:logistics-tracker-banner"]


@pytest.mark.django_db
def test_with_links_off_the_address_is_written_out_and_nothing_points_at_the_site(
    make_user, settings
):
    settings.EMAIL_LINKS = False
    settings.PUBLIC_BASE_URL = "https://logistics.example.org"
    content = EmailContent(
        subject="Your loan was approved",
        heading="Loan approved",
        action_label="Open loan",
        action_url="https://logistics.example.org/loans/1",
    )
    service.send(
        "loan_updates", service.recipients_for(make_user("m@example.com")), content, event="x"
    )
    row = EmailMessage.objects.get()
    for body in (row.body_html, row.body_text):
        # No address a filter could visit: no scheme, and the host name is broken by invisible
        # zero-width spaces, so it is not recognised as one either; it still reads as the address.
        assert "://" not in body
        assert "logistics.example.org" not in body
        # The site is named once, with no path: NTU's filter dropped a message naming the loan's
        # page and the settings page, and delivered it without them.
        visible = body.replace("​", "")
        assert visible.count("logistics.example.org") == 1
        assert "/loans/1" not in visible and "/settings" not in visible
    assert re.findall(r'<img src="([^"]*)"', row.body_html) == ["cid:logistics-tracker-banner"]
    assert "href=" not in row.body_html.replace('href="mailto:', "")
    text = row.body_text.replace("​", "")
    assert "Open loan: type logistics.example.org into your browser" in text
    assert "You can change which emails you receive in your notification settings." in text


def test_written_address_breaks_each_dot_of_the_host_name_only():
    from apps.notifications.content import written_address

    zw = "​"
    assert written_address("https://logistics.ntusu.org/login") == (
        f"logistics{zw}.ntusu{zw}.org/login"
    )
    assert written_address("https://logistics.ntusu.org/") == f"logistics{zw}.ntusu{zw}.org"
    assert written_address("https://a.example/x.y") == f"a{zw}.example/x.y"


@pytest.mark.django_db
def test_opted_out_users_are_skipped_but_outside_contacts_still_get_mail(make_user):
    user = make_user("m@example.com")
    service.set_preferences(user, {"loan_updates": False})
    queue(service.recipients_for(user, "outsider@example.org"))
    assert list(EmailMessage.objects.values_list("to_email", flat=True)) == ["outsider@example.org"]


@pytest.mark.django_db
def test_transactional_mail_ignores_preferences(make_user):
    user = make_user("m@example.com")
    service.set_preferences(user, {"loan_updates": False})
    created = service.send(None, service.recipients_for(user), CONTENT, event="account.invited")
    assert len(created) == 1


@pytest.mark.django_db
def test_dedupe_key_makes_sends_idempotent_per_recipient(make_user):
    user = make_user("m@example.com")
    people = service.recipients_for(user, "outsider@example.org")
    assert len(queue(people, dedupe_key="loan-due:1:2026-12-20")) == 2
    assert queue(people, dedupe_key="loan-due:1:2026-12-20") == []
    assert len(queue(people, dedupe_key="loan-due:1:2026-12-27")) == 2  # a new due date re-arms it
    assert EmailMessage.objects.count() == 4


@pytest.mark.django_db
def test_html_output_is_escaped(make_user):
    nasty = EmailContent(subject="s", heading="<script>alert(1)</script>", paragraphs=["a & b"])
    service.send(None, service.recipients_for("x@example.org"), nasty, event="x")
    html = EmailMessage.objects.get().body_html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html and "a &amp; b" in html


# --- Delivery ----------------------------------------------------------------------------------
@pytest.fixture
def smtp(settings):
    settings.EMAIL_TRANSPORT = "smtp"
    settings.SMTP_HOST = "smtp.example.org"
    return settings


@pytest.mark.django_db
def test_delivery_sends_and_marks_sent(smtp, make_user):
    queue(service.recipients_for("outsider@example.org"))
    assert service.deliver_pending() == 1
    row = EmailMessage.objects.get()
    assert row.status == EmailMessage.Status.SENT and row.sent_at and row.attempts == 1
    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sent.to == ["outsider@example.org"] and sent.subject == "Your loan was approved"
    assert sent.alternatives[0][1] == "text/html"


@pytest.mark.django_db
def test_failures_back_off_and_eventually_fail_permanently(settings, monkeypatch):
    queue(service.recipients_for("outsider@example.org"))

    class Broken:
        def send(self, message):
            raise TransportError("boom")

    monkeypatch.setattr(service, "get_transport", lambda: Broken())
    assert service.deliver_pending() == 1
    row = EmailMessage.objects.get()
    assert row.status == EmailMessage.Status.PENDING and row.attempts == 1
    assert row.last_error == "boom" and row.next_attempt_at > timezone.now()
    assert service.deliver_pending() == 0  # not due yet: no hot retry loop

    for _ in range(service.MAX_ATTEMPTS - 1):
        EmailMessage.objects.update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        service.deliver_pending()
    row.refresh_from_db()
    assert row.status == EmailMessage.Status.FAILED and row.attempts == service.MAX_ATTEMPTS


@pytest.mark.django_db
def test_console_transport_logs_instead_of_sending(settings, caplog):
    settings.EMAIL_TRANSPORT = "console"
    queue(service.recipients_for("outsider@example.org"))
    with caplog.at_level("INFO"):
        service.deliver_pending()
    assert "outsider@example.org" in caplog.text
    assert EmailMessage.objects.get().status == EmailMessage.Status.SENT
    assert mail.outbox == []


@pytest.mark.django_db
def test_unknown_transport_is_a_retryable_error_not_a_crash(settings):
    settings.EMAIL_TRANSPORT = "carrier-pigeon"
    queue(service.recipients_for("outsider@example.org"))
    service.deliver_pending()
    row = EmailMessage.objects.get()
    assert row.status == EmailMessage.Status.PENDING and "carrier-pigeon" in row.last_error


@pytest.mark.django_db
def test_a_transport_that_crashes_is_recorded_and_does_not_hold_up_the_other_mail(
    monkeypatch, caplog
):
    """Anything but a `TransportError` is a bug or a broken setup. It used to roll the message's
    transaction back and escape, so the same message was first in line on every pass and nothing
    behind it was ever sent."""
    sent = []

    class Crashing:
        def send(self, message):
            if message.to_email == "poison@example.org":
                raise ValueError("not a TransportError")
            sent.append(message.to_email)

    monkeypatch.setattr(service, "get_transport", lambda: Crashing())
    for address in ("poison@example.org", "a@example.org", "b@example.org"):
        queue(service.recipients_for(address))

    with pytest.raises(service.DeliveryError, match="1 of 3"):
        service.deliver_pending()

    assert sorted(sent) == ["a@example.org", "b@example.org"]  # the rest were still tried
    poison = EmailMessage.objects.get(to_email="poison@example.org")
    assert poison.status == EmailMessage.Status.PENDING and poison.attempts == 1
    assert "Unexpected ValueError: not a TransportError" in poison.last_error
    assert poison.next_attempt_at > timezone.now()  # it backs off like any other failure
    assert "The email transport crashed" in caplog.text
    assert service.deliver_pending() == 0  # and waits its turn: nothing raises, nothing repeats


@pytest.mark.django_db
def test_a_transport_that_keeps_crashing_fails_the_message_for_good(monkeypatch, caplog):
    class Crashing:
        def send(self, message):
            raise ValueError("still broken")

    monkeypatch.setattr(service, "get_transport", lambda: Crashing())
    queue(service.recipients_for("outsider@example.org"))

    for _ in range(service.MAX_ATTEMPTS):
        EmailMessage.objects.update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        with pytest.raises(service.DeliveryError):
            service.deliver_one()

    row = EmailMessage.objects.get()
    assert row.status == EmailMessage.Status.FAILED and row.attempts == service.MAX_ATTEMPTS
    assert "failed for good" in caplog.text
    assert service.deliver_one() is None  # a failed message is left alone
