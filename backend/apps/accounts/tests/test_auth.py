"""Sign-in behaviour. Microsoft is faked: we test OUR rules (invite-only, binding, tenant)."""

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts import microsoft
from apps.accounts.auth_views import safe_next
from apps.accounts.models import User

BASE = "http://localhost:5173"


@pytest.fixture
def ms(monkeypatch, settings):
    """Pretend Microsoft is configured; `ms.claims` is what the 'ID token' will contain."""
    settings.PUBLIC_BASE_URL = BASE
    settings.MS_TENANT_ID = "tenant-guid"
    settings.MS_CLIENT_ID = "client"
    settings.MS_CLIENT_SECRET = "secret"

    class Fake:
        claims = {"oid": "oid-1", "tid": "tenant-guid", "preferred_username": "ada@example.com"}
        result_override = None

    fake = Fake()
    monkeypatch.setattr(
        microsoft,
        "start_flow",
        lambda: {"auth_uri": "https://login.example/authorize", "state": "s"},
    )
    monkeypatch.setattr(
        microsoft,
        "finish_flow",
        lambda flow, params: fake.result_override or {"id_token_claims": dict(fake.claims)},
    )
    return fake


def sign_in(client, next_path="/loans"):
    client.get("/api/auth/microsoft/login", {"next": next_path})
    return client.get("/api/auth/microsoft/callback", {"code": "x", "state": "s"})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/loans?tab=out", "/loans?tab=out"),
        ("//evil.example", "/"),
        ("https://evil.example", "/"),
        ("/\\evil.example", "/"),
        ("", "/"),
        (None, "/"),
    ],
)
def test_safe_next_blocks_open_redirects(value, expected):
    assert safe_next(value) == expected


@pytest.mark.django_db
def test_login_redirects_to_microsoft(client, ms):
    response = client.get("/api/auth/microsoft/login", {"next": "/inventory"})
    assert response.status_code == 302
    assert response["Location"] == "https://login.example/authorize"


@pytest.mark.django_db
def test_login_without_configuration_redirects_with_error(client, settings):
    settings.MS_CLIENT_ID = ""
    response = client.get("/api/auth/microsoft/login")
    assert response["Location"] == f"{BASE}/login?error=microsoft_not_configured"


@pytest.mark.django_db
def test_invited_user_signs_in_and_oid_is_bound(client, ms, make_user):
    user = make_user("ada@example.com", role="OSC Staff")
    response = sign_in(client, "/loans")
    assert response["Location"] == f"{BASE}/loans"
    user.refresh_from_db()
    assert user.microsoft_oid == "oid-1"
    assert user.last_login is not None
    assert client.get("/api/auth/me").json()["email"] == "ada@example.com"


@pytest.mark.django_db
def test_uninvited_account_is_rejected(client, ms, seeded):
    response = sign_in(client)
    assert response["Location"] == f"{BASE}/login?error=not_invited"
    assert User.objects.count() == 0
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_deactivated_user_is_rejected(client, ms, make_user):
    make_user("ada@example.com", is_active=False)
    assert sign_in(client)["Location"] == f"{BASE}/login?error=inactive"


@pytest.mark.django_db
def test_email_bound_to_another_microsoft_identity_is_rejected(client, ms, make_user):
    make_user("ada@example.com", microsoft_oid="someone-else")
    assert sign_in(client)["Location"] == f"{BASE}/login?error=account_mismatch"


@pytest.mark.django_db
def test_returning_user_is_matched_by_oid_even_if_email_changed(client, ms, make_user):
    user = make_user("old@example.com", microsoft_oid="oid-1")
    assert sign_in(client)["Location"] == f"{BASE}/loans"
    assert client.get("/api/auth/me").json()["id"] == user.id


@pytest.mark.django_db
def test_wrong_tenant_is_rejected(client, ms, make_user):
    make_user("ada@example.com")
    ms.claims["tid"] = "another-tenant"
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"


@pytest.mark.django_db
def test_failed_token_exchange_is_reported_without_details(client, ms, make_user):
    make_user("ada@example.com")
    ms.result_override = {"error": "invalid_grant", "error_description": "secret detail"}
    response = sign_in(client)
    assert response["Location"] == f"{BASE}/login?error=microsoft_failed"
    assert "secret" not in response["Location"]


@pytest.mark.django_db
def test_callback_without_a_started_flow_is_rejected(client, ms):
    response = client.get("/api/auth/microsoft/callback", {"code": "x", "state": "s"})
    assert response["Location"] == f"{BASE}/login?error=session_expired"


@pytest.mark.django_db
def test_display_name_is_filled_from_the_microsoft_profile(client, ms, make_user):
    user = make_user("ada@example.com")
    ms.claims["name"] = "Ada Lovelace"
    sign_in(client)
    user.refresh_from_db()
    assert user.display_name == "Ada Lovelace"


@pytest.mark.django_db
def test_me_exposes_permissions_and_committees(make_user, api_client):
    user = make_user("w@example.com", committees=["WIC"])
    body = api_client(user).get("/api/auth/me").json()
    assert body["role"]["name"] == "Committee Member"
    assert "loans.request" in body["permissions"]
    assert [c["name"] for c in body["committees"]] == ["WIC"]


@pytest.mark.django_db
def test_my_committees_carry_what_a_picker_needs_to_name_and_group_them(make_user, api_client):
    """A member's committee list is their only picker options, so it needs the full name too."""
    user = make_user("w@example.com", committees=["WIC"])
    [committee] = api_client(user).get("/api/auth/me").json()["committees"]
    assert committee["full_name"] == "Wellbeing Initiatives Committee"
    assert committee["division"] == "policy"


@pytest.mark.django_db
def test_me_carries_the_saved_theme_for_the_spa(make_user, api_client):
    user = make_user("w@example.com")
    assert api_client(user).get("/api/auth/me").json()["theme"] == "system"
    User.objects.filter(pk=user.pk).update(theme="dark")
    # A fresh request loads the user again, as the SPA does on every page load.
    assert api_client(User.objects.get(pk=user.pk)).get("/api/auth/me").json()["theme"] == "dark"


@pytest.mark.django_db
def test_signing_in_returns_the_saved_theme(client, make_user):
    make_user("w@example.com", theme="light")
    with override_settings(DEV_LOGIN_ENABLED=True):
        response = client.post(
            "/api/auth/dev/login", {"email": "w@example.com"}, content_type="application/json"
        )
    assert response.json()["theme"] == "light"
    assert client.get("/api/auth/me").json()["theme"] == "light"


@pytest.mark.django_db
def test_me_cannot_be_used_to_change_the_theme(make_user, api_client):
    user = make_user("w@example.com")
    response = api_client(user).patch("/api/auth/me", {"theme": "dark"})
    assert response.status_code == 405
    user.refresh_from_db()
    assert user.theme == "system"


@pytest.mark.django_db
def test_logout_ends_the_session(make_user):
    user = make_user("w@example.com")
    client = APIClient(enforce_csrf_checks=False)
    client.force_login(user)
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_deactivating_a_user_ends_their_session(make_user):
    user = make_user("w@example.com")
    client = APIClient()
    client.force_login(user)
    assert client.get("/api/auth/me").status_code == 200
    User.objects.filter(pk=user.pk).update(is_active=False)
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_config_reports_available_sign_in_methods(client, ms):
    assert client.get("/api/auth/config").json() == {
        "microsoft_enabled": True,
        "dev_login_enabled": False,
    }


@pytest.mark.django_db
def test_dev_login_is_unavailable_by_default(client, make_user):
    make_user("w@example.com")
    assert client.get("/api/auth/dev/users").status_code == 404
    assert client.post("/api/auth/dev/login", {"email": "w@example.com"}).status_code == 404


@pytest.mark.django_db
def test_dev_login_works_only_when_enabled(client, make_user):
    make_user("w@example.com")
    with override_settings(DEV_LOGIN_ENABLED=True):
        assert client.get("/api/auth/dev/users").json()[0]["email"] == "w@example.com"
        response = client.post(
            "/api/auth/dev/login", {"email": "w@example.com"}, content_type="application/json"
        )
        assert response.status_code == 200
    assert client.get("/api/auth/me").status_code == 200
