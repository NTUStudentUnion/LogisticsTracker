"""Sign-in behaviour. Microsoft is faked: we test OUR rules (invite-only, binding, tenant)."""

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts import microsoft
from apps.accounts.auth_views import safe_next
from apps.accounts.models import User

BASE = "http://localhost:5173"


def make_certificate(not_after=None):
    """A throwaway RSA key and its self-signed certificate, as PEM: (key, certificate)."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Logistics Tracker test")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.datetime(2026, 1, 1))
        .not_valid_after(not_after or datetime.datetime(9999, 12, 31, 23, 59, 59))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return key_pem, certificate.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture(scope="session")
def certificate():
    return make_certificate()


@pytest.fixture
def ms(monkeypatch, settings, certificate):
    """Pretend Microsoft is configured; `ms.claims` is what the 'ID token' will contain."""
    settings.PUBLIC_BASE_URL = BASE
    settings.MS_TENANT_ID = "tenant-guid"
    settings.MS_CLIENT_ID = "client"
    settings.MS_CLIENT_CERTIFICATE = certificate[0] + certificate[1]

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
    user = make_user("ada@example.com", display_name="")
    ms.claims["name"] = "Ada Lovelace"
    sign_in(client)
    user.refresh_from_db()
    assert user.display_name == "Ada Lovelace"
    # Still only a suggestion: the person is asked to keep it or change it.
    assert user.display_name_confirmed is False


@pytest.mark.django_db
def test_the_suggested_name_loses_the_directorys_hash_signs(client, ms, make_user):
    user = make_user("ada@example.com", display_name="")
    ms.claims["name"] = "#Students' Union-Information Technology Committee Chairperson#"
    sign_in(client)
    user.refresh_from_db()
    assert user.display_name == "Students' Union-Information Technology Committee Chairperson"


@pytest.mark.django_db
def test_a_chosen_display_name_is_never_replaced_at_sign_in(client, ms, make_user):
    user = make_user("ada@example.com", display_name="Ada")
    ms.claims["name"] = "#LOVELACE ADA#"
    sign_in(client)
    user.refresh_from_db()
    assert (user.display_name, user.display_name_confirmed) == ("Ada", True)


@pytest.mark.django_db
def test_a_blank_microsoft_name_keeps_the_guess_from_the_email(client, ms, make_user):
    user = make_user("ada.lovelace@example.com", display_name="")
    ms.claims["preferred_username"] = "ada.lovelace@example.com"
    ms.claims["name"] = "##"
    sign_in(client)
    user.refresh_from_db()
    assert (user.display_name, user.display_name_confirmed) == ("Ada Lovelace", False)


@pytest.mark.django_db
def test_me_says_whether_the_name_has_been_chosen(make_user, api_client):
    guessed = make_user("ada@example.com", display_name="")
    chosen = make_user("bob@example.com", display_name="Bob")
    assert api_client(guessed).get("/api/auth/me").json()["display_name_confirmed"] is False
    assert api_client(chosen).get("/api/auth/me").json()["display_name_confirmed"] is True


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


# --- Which tenant, and which claims, sign-in trusts -----------------------------------------------
# The `email`, `preferred_username` and `upn` claims are written by whoever administers the tenant
# that issued the token. They identify a person only when that tenant is the union's own, so the
# tenant is checked before any of them is read.


@pytest.mark.django_db
@pytest.mark.parametrize("claim", ["email", "preferred_username", "upn", "emails"])
def test_a_token_from_another_tenant_is_refused_whichever_claim_carries_the_invited_address(
    client, ms, make_user, claim
):
    pending_admin = make_user("boss@example.com", role="Admin")
    ms.claims = {
        "oid": "attacker-oid",
        "tid": "attackers-own-tenant",
        "preferred_username": "attacker@evil.example",
        claim: ["boss@example.com"] if claim == "emails" else "boss@example.com",
    }
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"
    pending_admin.refresh_from_db()
    assert pending_admin.microsoft_oid is None
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.django_db
def test_a_token_with_no_tenant_is_refused(client, ms, make_user):
    make_user("ada@example.com")
    del ms.claims["tid"]
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"


@pytest.mark.django_db
def test_the_service_checks_the_tenant_itself_before_looking_anyone_up(make_user, settings):
    from apps.accounts.services import SignInError, resolve_microsoft_sign_in

    settings.MS_TENANT_ID = "tenant-guid"
    user = make_user("boss@example.com", role="Admin")
    result = resolve_microsoft_sign_in(
        {"oid": "x", "tid": "elsewhere", "email": "boss@example.com"}
    )
    assert result.error == SignInError.WRONG_TENANT
    assert result.user is None
    user.refresh_from_db()
    assert user.microsoft_oid is None


@pytest.mark.django_db
def test_a_returning_person_from_another_tenant_is_refused_even_with_a_bound_oid(
    client, ms, make_user
):
    make_user("ada@example.com", microsoft_oid="oid-1")
    ms.claims["tid"] = "another-tenant"
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"


@pytest.mark.django_db
def test_an_invitation_typed_as_the_mailbox_alias_still_signs_in_inside_the_tenant(
    client, ms, make_user
):
    """Sign-in name differs from the invited address, which is the mailbox (`email`) address."""
    user = make_user("ada.lovelace@example.com")
    ms.claims = {
        "oid": "oid-1",
        "tid": "tenant-guid",
        "preferred_username": "e0123456@u.example.com",
        "email": "ada.lovelace@example.com",
    }
    assert sign_in(client)["Location"] == f"{BASE}/loans"
    user.refresh_from_db()
    assert user.microsoft_oid == "oid-1"


@pytest.mark.django_db
def test_the_sign_in_name_is_matched_before_the_mailbox_address(client, ms, make_user):
    """If the sign-in name matches one invitation and the mailbox another, the first one wins."""
    mine = make_user("ada@example.com")
    theirs = make_user("grace@example.com", role="Admin")
    ms.claims = {
        "oid": "oid-1",
        "tid": "tenant-guid",
        "preferred_username": "ada@example.com",
        "email": "grace@example.com",
    }
    sign_in(client)
    mine.refresh_from_db()
    theirs.refresh_from_db()
    assert mine.microsoft_oid == "oid-1"
    assert theirs.microsoft_oid is None


def test_candidate_emails_lists_the_sign_in_name_first():
    from apps.accounts.services import candidate_emails

    claims = {
        "email": "Mail@x.com",
        "preferred_username": "login@x.com",
        "upn": "login@x.com",
        "emails": ["other@x.com", "mail@x.com", 5],
    }
    assert candidate_emails(claims) == ["login@x.com", "mail@x.com", "other@x.com"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "alias", ["common", "organizations", "consumers", "Common", " ORGANIZATIONS "]
)
def test_a_multi_tenant_setting_signs_nobody_in_unless_debug_is_on(
    client, ms, make_user, settings, alias
):
    make_user("ada@example.com")
    settings.MS_TENANT_ID = alias
    settings.DEBUG = False
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"
    # A development site may still use one: only the invitation list limits who gets in there.
    settings.DEBUG = True
    assert sign_in(client)["Location"] == f"{BASE}/loans"


@pytest.mark.django_db
def test_a_blank_tenant_signs_nobody_in(ms, make_user, settings):
    from apps.accounts.services import SignInError, resolve_microsoft_sign_in

    make_user("ada@example.com")
    settings.MS_TENANT_ID = ""
    assert resolve_microsoft_sign_in(ms.claims).error == SignInError.WRONG_TENANT


@pytest.mark.django_db
def test_a_tenant_given_as_a_domain_needs_a_tenant_id_and_a_sign_in_name_in_that_domain(
    client, ms, make_user, settings
):
    settings.MS_TENANT_ID = "u.example.com"
    make_user("ada@u.example.com")
    ms.claims = {"oid": "oid-1", "tid": "any-guid", "preferred_username": "ada@u.example.com"}
    assert sign_in(client)["Location"] == f"{BASE}/loans"

    client.post("/api/auth/logout")
    ms.claims = {"oid": "oid-2", "preferred_username": "ada@u.example.com"}
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"
    ms.claims = {
        "oid": "oid-3",
        "tid": "any-guid",
        "preferred_username": "x@evil.example",
        "email": "ada@u.example.com",
    }
    assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"


HOME = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
EXTRA = "9f8e7d6c-5b4a-4392-8180-7f6e5d4c3b2a"


@pytest.fixture
def two_tenants(ms, settings):
    """The home directory plus one extra directory allowed by `MS_EXTRA_TENANT_IDS`."""
    settings.MS_TENANT_ID = HOME
    settings.MS_EXTRA_TENANT_IDS = (EXTRA,)
    settings.DEBUG = False
    return ms


class TestExtraTenants:
    """`MS_EXTRA_TENANT_IDS`: other directories whose accounts may sign in, by ID only."""

    @pytest.mark.django_db
    def test_an_account_from_the_home_or_the_extra_directory_signs_in(
        self, client, two_tenants, make_user
    ):
        make_user("ada@example.com")
        make_user("e0123456@u.example.com")
        two_tenants.claims = {"oid": "oid-1", "tid": HOME, "preferred_username": "ada@example.com"}
        assert sign_in(client)["Location"] == f"{BASE}/loans"
        client.post("/api/auth/logout")
        two_tenants.claims = {
            "oid": "oid-2",
            "tid": EXTRA.upper(),
            "preferred_username": "E0123456@u.example.com",
        }
        assert sign_in(client)["Location"] == f"{BASE}/loans"

    @pytest.mark.django_db
    @pytest.mark.parametrize("tid", ["11111111-2222-3333-4444-555555555555", "", None])
    def test_any_other_directory_is_refused(self, client, two_tenants, make_user, tid):
        pending = make_user("ada@example.com")
        two_tenants.claims = {"oid": "oid-1", "preferred_username": "ada@example.com"}
        if tid is not None:
            two_tenants.claims["tid"] = tid
        assert sign_in(client)["Location"] == f"{BASE}/login?error=wrong_tenant"
        pending.refresh_from_db()
        assert pending.microsoft_oid is None

    @pytest.mark.django_db
    def test_the_extra_directory_cannot_claim_an_invitation_by_mailbox_address(
        self, client, two_tenants, make_user
    ):
        """Its administrators may type any `mail`; only the sign-in name is matched for it."""
        pending_admin = make_user("boss@example.com", role="Admin")
        two_tenants.claims = {
            "oid": "oid-x",
            "tid": EXTRA,
            "preferred_username": "someone@other.example",
            "email": "boss@example.com",
            "emails": ["boss@example.com"],
        }
        assert sign_in(client)["Location"] == f"{BASE}/login?error=not_invited"
        pending_admin.refresh_from_db()
        assert pending_admin.microsoft_oid is None

    @pytest.mark.django_db
    def test_the_home_directory_still_matches_a_mailbox_alias(self, client, two_tenants, make_user):
        user = make_user("ada.lovelace@example.com")
        two_tenants.claims = {
            "oid": "oid-1",
            "tid": HOME,
            "preferred_username": "e0123456@u.example.com",
            "email": "ada.lovelace@example.com",
        }
        assert sign_in(client)["Location"] == f"{BASE}/loans"
        user.refresh_from_db()
        assert user.microsoft_oid == "oid-1"

    @pytest.mark.django_db
    def test_an_alias_as_home_tenant_signs_nobody_in_even_in_debug(self, ms, make_user, settings):
        from apps.accounts.services import SignInError, resolve_microsoft_sign_in

        make_user("ada@example.com")
        settings.MS_TENANT_ID = "common"
        settings.MS_EXTRA_TENANT_IDS = (EXTRA,)
        settings.DEBUG = True
        claims = {"oid": "o", "tid": EXTRA, "preferred_username": "ada@example.com"}
        assert resolve_microsoft_sign_in(claims).error == SignInError.WRONG_TENANT

    def test_sign_in_starts_at_the_organizations_endpoint_only_with_extra_tenants(self, settings):
        settings.MS_TENANT_ID = HOME
        settings.MS_EXTRA_TENANT_IDS = ()
        assert microsoft.authority() == f"https://login.microsoftonline.com/{HOME}"
        settings.MS_EXTRA_TENANT_IDS = (EXTRA,)
        assert microsoft.authority() == "https://login.microsoftonline.com/organizations"

    def test_candidate_emails_can_leave_the_mailbox_claims_out(self):
        from apps.accounts.services import candidate_emails

        claims = {"preferred_username": "a@x.com", "upn": "b@x.com", "email": "c@x.com"}
        assert candidate_emails(claims, mailbox=False) == ["a@x.com", "b@x.com"]


class TestTheCertificateCredential:
    """`MS_CLIENT_CERTIFICATE`: the private key and its certificate, never a client secret."""

    def test_a_key_and_its_certificate_in_either_order_make_a_credential(
        self, settings, certificate
    ):
        key, cert = certificate
        for pem in (key + cert, f"\n{cert}\n{key}\n"):
            settings.MS_CLIENT_CERTIFICATE = pem
            assert microsoft.client_credential() == {
                "private_key": key.strip(),
                "public_certificate": cert.strip(),
            }

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        "value",
        ["", "placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add"],
    )
    def test_blank_or_the_placeholder_leaves_sign_in_off(self, client, settings, value):
        settings.MS_TENANT_ID = "tenant-guid"
        settings.MS_CLIENT_ID = "client"
        settings.MS_CLIENT_CERTIFICATE = value
        settings.PUBLIC_BASE_URL = BASE
        assert microsoft.client_credential() is None
        assert microsoft.is_configured() is False
        response = client.get("/api/auth/microsoft/login")
        assert response["Location"] == f"{BASE}/login?error=microsoft_not_configured"

    def test_a_key_or_a_certificate_alone_is_unusable(self, settings, certificate, caplog):
        for pem in certificate:
            settings.MS_CLIENT_CERTIFICATE = pem
            assert microsoft.client_credential() is None
        assert "MS_CLIENT_CERTIFICATE is set but unusable" in caplog.text

    def test_a_key_that_does_not_belong_to_the_certificate_is_unusable(self, settings, certificate):
        other_key, _ = make_certificate()
        settings.MS_CLIENT_CERTIFICATE = other_key + certificate[1]
        assert microsoft.client_credential() is None

    def test_an_encrypted_key_is_unusable(self, settings, certificate):
        from cryptography.hazmat.primitives import serialization

        key = serialization.load_pem_private_key(certificate[0].encode(), password=None)
        encrypted = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"passphrase"),
        ).decode()
        settings.MS_CLIENT_CERTIFICATE = encrypted + certificate[1]
        assert microsoft.client_credential() is None

    def test_msal_signs_with_it_naming_the_certificate_by_its_sha256_thumbprint(
        self, settings, certificate
    ):
        """Builds MSAL's client assertion through a stub HTTP client: no network, no SHA-1."""
        import base64
        import hashlib
        import json

        import msal
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        settings.MS_CLIENT_CERTIFICATE = certificate[0] + certificate[1]
        posted = {}
        authority = "https://login.microsoftonline.com/tenant-guid"

        class Response:
            status_code = 200
            headers: dict = {}

            def __init__(self, body):
                self.text = json.dumps(body)

            def raise_for_status(self):
                pass

        class Http:
            def get(self, url, **kwargs):
                return Response(
                    {
                        "authorization_endpoint": f"{authority}/oauth2/v2.0/authorize",
                        "token_endpoint": f"{authority}/oauth2/v2.0/token",
                        "issuer": "https://login.microsoftonline.com/tenant-guid/v2.0",
                    }
                )

            def post(self, url, data=None, **kwargs):
                posted.update(data)
                return Response({"error": "invalid_grant", "error_description": "stub"})

            def close(self):
                pass

        app = msal.ConfidentialClientApplication(
            "client",
            client_credential=microsoft.client_credential(),
            authority=authority,
            http_client=Http(),
            instance_discovery=False,
        )
        app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
        assertion = posted["client_assertion"]
        assertion = assertion.decode() if isinstance(assertion, bytes) else assertion
        header = json.loads(base64.urlsafe_b64decode(assertion.split(".")[0] + "=="))
        assert header["alg"] == "PS256"
        assert "x5t" not in header
        der = x509.load_pem_x509_certificate(certificate[1].encode()).public_bytes(
            serialization.Encoding.DER
        )
        expected = base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode()
        assert header["x5t#S256"].rstrip("=") == expected.rstrip("=")


def test_the_settings_and_the_microsoft_module_name_the_same_multi_tenant_aliases():
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parents[3] / "config" / "settings.py").read_text("utf-8")
    match = re.search(r"_MS_MULTI_TENANT_ALIASES = frozenset\(\{([^}]*)\}\)", source)
    assert match
    in_settings = set(re.findall(r'"(\w+)"', match.group(1)))
    assert in_settings == microsoft.MULTI_TENANT_ALIASES
