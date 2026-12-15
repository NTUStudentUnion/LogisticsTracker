import pytest

from apps.notifications import service
from apps.notifications.models import EmailMessage

from .test_service import CONTENT


@pytest.mark.django_db
def test_my_preferences_list_only_my_categories(make_user, api_client):
    member = make_user("m@example.com")
    body = api_client(member).get("/api/v1/me/notifications/").json()
    assert [c["key"] for c in body] == [
        "loan_updates",
        "loan_reminders",
        "storage_updates",
        "storage_reminders",
    ]
    assert all(c["enabled"] for c in body)


@pytest.mark.django_db
def test_i_can_switch_categories_off_and_back_on(make_user, api_client):
    member = make_user("m@example.com")
    client = api_client(member)
    response = client.put("/api/v1/me/notifications/", {"preferences": {"loan_reminders": False}})
    assert response.status_code == 200
    by_key = {c["key"]: c["enabled"] for c in response.json()}
    assert by_key["loan_reminders"] is False and by_key["loan_updates"] is True
    # ...and the sending side honours it.
    created = service.send(
        "loan_reminders", service.recipients_for(member), CONTENT, event="loan.due_soon"
    )
    assert created == []


@pytest.mark.django_db
def test_i_cannot_opt_into_categories_my_role_does_not_offer(make_user, api_client):
    member = make_user("m@example.com")
    response = api_client(member).put(
        "/api/v1/me/notifications/", {"preferences": {"ops_digest": True}}
    )
    assert response.status_code == 400
    assert response.json()["preferences"] == ["Unknown or unavailable categories: ops_digest"]
    assert not member.notification_preferences.exists()


@pytest.mark.django_db
def test_profile_can_be_read_and_the_name_and_phone_changed(make_user, api_client):
    member = make_user("m@example.com", display_name="Old Name")
    client = api_client(member)
    response = client.patch(
        "/api/v1/me/", {"display_name": "New Name", "phone": "9123 4567", "email": "x@y.z"}
    )
    assert response.status_code == 200
    member.refresh_from_db()
    assert (member.display_name, member.phone, member.email) == (
        "New Name",
        "9123 4567",
        "m@example.com",
    )


@pytest.mark.django_db
def test_outbox_is_for_settings_managers_only(make_user, api_client):
    EmailMessage.objects.create(
        to_email="a@b.c", subject="s", body_text="t", body_html="h", event="x"
    )
    assert api_client(make_user("m@example.com")).get("/api/v1/emails/").status_code == 403
    manager = make_user("mgr@example.com", role="OSC Manager")
    assert api_client(manager).get("/api/v1/emails/").json()["count"] == 1


@pytest.mark.django_db
def test_failed_mail_can_be_retried_and_pending_mail_cancelled(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    client = api_client(manager)
    failed = EmailMessage.objects.create(
        to_email="a@b.c",
        subject="s",
        body_text="t",
        body_html="h",
        event="x",
        status=EmailMessage.Status.FAILED,
        attempts=6,
    )
    assert client.post(f"/api/v1/emails/{failed.id}/cancel/").status_code == 409
    assert client.post(f"/api/v1/emails/{failed.id}/retry/").status_code == 200
    failed.refresh_from_db()
    assert failed.status == EmailMessage.Status.PENDING and failed.attempts == 0
    assert client.post(f"/api/v1/emails/{failed.id}/retry/").status_code == 409
    assert client.post(f"/api/v1/emails/{failed.id}/cancel/").status_code == 200


@pytest.mark.django_db
def test_inviting_a_user_queues_a_transactional_invitation(make_user, api_client):
    from apps.accounts.models import Role

    admin = make_user("admin@example.com", role="Admin", display_name="Ada Admin")
    role = Role.objects.get(name="Committee Member")
    response = api_client(admin).post(
        "/api/v1/users/", {"email": "new@example.com", "display_name": "New", "role": role.id}
    )
    assert response.status_code == 201
    invite = EmailMessage.objects.get(to_email="new@example.com")
    assert invite.event == "account.invited" and invite.category == ""
    assert "Ada Admin" in invite.body_text
    assert invite.subject == "Your access to the NTUSU Logistics Tracker"
    assert "Open the Logistics Tracker: http://localhost:5173/" in invite.body_text
    # What NTU's mail filter took for a request for credentials (accounts/emails.py) stays out.
    for body in (invite.subject, invite.body_text, invite.body_html):
        lowered = body.lower()
        assert "microsoft" not in lowered and "sign in" not in lowered and "invited" not in lowered

    user_id = response.json()["id"]
    assert api_client(admin).post(f"/api/v1/users/{user_id}/resend-invite/").status_code == 204
    assert EmailMessage.objects.filter(to_email="new@example.com").count() == 2


@pytest.mark.django_db
def test_resending_an_invite_to_someone_who_already_signed_in_is_refused(make_user, api_client):
    admin = make_user("admin@example.com", role="Admin")
    user = make_user("in@example.com", microsoft_oid="oid")
    assert api_client(admin).post(f"/api/v1/users/{user.id}/resend-invite/").status_code == 409
