"""The web half of the OAuth sign-in: the consent screen's API and the person's connections.

Session sign-in only, with CSRF on for the answer. An assistant's token or a personal key must be
useless here (it could otherwise approve a wider connection for itself), which `test_token_api.py`
also proves for every REST endpoint; the two checks that matter most are repeated for these.
"""

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from rest_framework.test import APIClient

from apps.accounts import oauth, services
from apps.accounts.models import OAuthCode, OAuthConnection
from apps.audit.models import AuditEntry

pytestmark = pytest.mark.django_db

URL = "/api/v1/oauth/authorization/"
LIST = "/api/v1/me/connections/"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def pkce_challenge() -> str:
    digest = hashlib.sha256(secrets.token_urlsafe(48).encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@pytest.fixture
def client_id():
    return oauth.register_client({"client_name": "Claude", "redirect_uris": [CALLBACK]}).client_id


@pytest.fixture
def params(client_id):
    return {
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "response_type": "code",
        "code_challenge": pkce_challenge(),
        "code_challenge_method": "S256",
        "state": "abc",
    }


@pytest.fixture
def signed_in(member):
    """The member's browser, CSRF checks on: (client, csrf_token)."""
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(member)
    client.get("/api/auth/me")
    return client, client.cookies["csrftoken"].value


def answer(signed_in, params, decision="allow", scope_choice="read", **extra):
    client, csrf = signed_in
    body = {**params, "decision": decision, **extra}
    if scope_choice is not None:
        body["scope_choice"] = scope_choice
    return client.post(URL, body, format="json", HTTP_X_CSRFTOKEN=csrf)


def query_of(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


# --- Looking at a request ----------------------------------------------------------------------
class TestLookingAtARequest:
    def test_it_says_who_is_asking_and_where_the_person_would_be_sent(self, signed_in, params):
        response = signed_in[0].get(URL, params)
        assert response.status_code == 200
        assert response.json() == {
            "client": {"name": "Claude"},
            "redirect_label": "claude.ai",
            "on_this_computer": False,
            "asked_to_act": False,
            "replaces_existing": False,
            "other_connections": 0,
            "max_connections": 10,
            "lasts_days": 90,
        }

    def test_it_notes_when_the_assistant_asked_to_make_changes(self, signed_in, params):
        asked = signed_in[0].get(URL, {**params, "scope": "mcp:read mcp:act"}).json()
        assert asked["asked_to_act"] is True
        plain = signed_in[0].get(URL, {**params, "scope": "mcp:read"}).json()
        assert plain["asked_to_act"] is False

    def test_an_app_on_this_computer_says_so(self, signed_in):
        client = oauth.register_client(
            {"client_name": "Inspector", "redirect_uris": ["http://localhost:6274/cb"]}
        )
        asked = signed_in[0].get(
            URL,
            {
                "client_id": client.client_id,
                "redirect_uri": "http://localhost:6274/cb",
                "response_type": "code",
                "code_challenge": pkce_challenge(),
                "code_challenge_method": "S256",
            },
        )
        assert asked.json()["on_this_computer"] is True
        assert asked.json()["redirect_label"] == "localhost:6274"

    def test_it_says_when_this_assistant_is_already_connected_and_how_many_others(
        self, signed_in, member, params, client_id
    ):
        other = oauth.register_client({"client_name": "Other", "redirect_uris": [CALLBACK]})
        for client in (other,):
            _approve_and_trade(member, client)
        again = signed_in[0].get(URL, params).json()
        assert (again["replaces_existing"], again["other_connections"]) == (False, 1)
        _approve_and_trade(member, oauth._find_client(client_id))
        again = signed_in[0].get(URL, params).json()
        assert (again["replaces_existing"], again["other_connections"]) == (True, 1)

    def test_a_request_that_cannot_be_trusted_is_a_400_that_never_redirects(
        self, signed_in, params
    ):
        for broken in (
            {**params, "client_id": "nope"},
            {**params, "redirect_uri": "https://evil.example/cb"},
            {key: value for key, value in params.items() if key != "client_id"},
        ):
            response = signed_in[0].get(URL, broken)
            assert response.status_code == 400
            assert response.json()["code"] == "invalid_request"
            assert "return_url" not in response.json()

    def test_any_other_fault_carries_the_address_to_tell_the_assistant(self, signed_in, params):
        response = signed_in[0].get(URL, {**params, "response_type": "token"})
        assert response.status_code == 400
        body = response.json()
        assert body["code"] == "unsupported_response_type"
        sent = query_of(body["return_url"])
        assert sent["error"] == "unsupported_response_type" and sent["state"] == "abc"
        assert body["return_url"].startswith(CALLBACK)

    def test_looking_makes_nothing(self, signed_in, params):
        signed_in[0].get(URL, params)
        assert not OAuthCode.objects.exists() and not OAuthConnection.objects.exists()


# --- Answering ---------------------------------------------------------------------------------
class TestAnswering:
    def test_allowing_read_only_sends_the_browser_back_with_a_code(self, signed_in, params):
        response = answer(signed_in, params, scope_choice="read")
        assert response.status_code == 200
        url = response.json()["redirect_url"]
        sent = query_of(url)
        assert url.startswith(CALLBACK + "?")
        assert sent["state"] == "abc" and sent["code"].startswith("lt_cod_")
        assert OAuthCode.objects.get().scope == "read"

    def test_the_person_may_choose_to_let_it_act(self, signed_in, params):
        answer(signed_in, params, scope_choice="read_write")
        assert OAuthCode.objects.get().scope == "read_write"

    def test_the_choice_is_the_persons_whatever_the_assistant_asked_for(self, signed_in, params):
        answer(signed_in, {**params, "scope": "mcp:read mcp:act"}, scope_choice="read")
        assert OAuthCode.objects.get().scope == "read"

    @pytest.mark.parametrize("choice", [None, "", "admin", "write"])
    def test_allowing_needs_one_of_the_two_choices(self, signed_in, params, choice):
        response = answer(signed_in, params, scope_choice=choice)
        assert response.status_code == 400
        assert "scope_choice" in response.json()
        assert not OAuthCode.objects.exists()

    def test_saying_no_tells_the_assistant_and_makes_nothing(self, signed_in, params):
        response = answer(signed_in, params, decision="deny", scope_choice=None)
        assert response.status_code == 200
        sent = query_of(response.json()["redirect_url"])
        assert sent["error"] == "access_denied" and sent["state"] == "abc"
        assert not OAuthCode.objects.exists()

    @pytest.mark.parametrize("decision", ["", "maybe", None])
    def test_the_decision_is_allow_or_deny(self, signed_in, params, decision):
        client, csrf = signed_in
        response = client.post(
            URL, {**params, "decision": decision}, format="json", HTTP_X_CSRFTOKEN=csrf
        )
        assert response.status_code == 400

    def test_a_broken_request_is_not_answered(self, signed_in, params):
        response = answer(signed_in, {**params, "code_challenge_method": "plain"})
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_request"
        assert not OAuthCode.objects.exists()

    def test_the_eleventh_assistant_is_a_409_that_says_what_to_do(self, signed_in, member, params):
        for number in range(oauth.MAX_ACTIVE_CONNECTIONS):
            client = oauth.register_client(
                {"client_name": f"Assistant {number}", "redirect_uris": [CALLBACK]}
            )
            _approve_and_trade(member, client)
        response = answer(signed_in, params)
        assert response.status_code == 409
        assert response.json()["code"] == "connection_limit"
        assert "Disconnect" in response.json()["detail"]
        assert not OAuthCode.objects.exists() or OAuthCode.objects.filter(used_at=None).count() == 0

    def test_it_asks_the_server_not_the_browser_how_long_it_lasts(self, signed_in, params):
        # nothing the browser sends can change the code's scope, client or address
        answer(
            signed_in,
            params,
            scope_choice="read",
            user=1,
            expires_at="2099-01-01T00:00:00Z",
            redirect_url="https://evil.example",
        )
        code = OAuthCode.objects.get()
        assert code.redirect_uri == CALLBACK and code.user.email == "member@example.com"


def _approve_and_trade(user, client):
    challenge_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(challenge_verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    asked = oauth.parse_authorization_request(
        {
            "client_id": client.client_id,
            "redirect_uri": client.redirect_uris[0],
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    code = query_of(oauth.approve(user, asked, "read"))["code"]
    oauth.exchange_code(
        client_id=client.client_id,
        code=code,
        redirect_uri=asked.redirect_uri,
        code_verifier=challenge_verifier,
    )


# --- Who may use it ----------------------------------------------------------------------------
class TestWhoMayUseIt:
    def test_signing_in_is_required(self, params):
        assert APIClient().get(URL, params).status_code == 401
        assert (
            APIClient().post(URL, {**params, "decision": "allow"}, format="json").status_code == 401
        )
        assert APIClient().get(LIST).status_code == 401
        assert APIClient().delete(f"{LIST}1/").status_code == 401

    def test_answering_without_the_csrf_token_is_refused(self, signed_in, params):
        client, _ = signed_in
        response = client.post(
            URL, {**params, "decision": "allow", "scope_choice": "read"}, format="json"
        )
        assert response.status_code == 403
        assert not OAuthCode.objects.exists()

    def test_disconnecting_without_the_csrf_token_is_refused(self, signed_in, member):
        _approve_and_trade(member, oauth.register_client({"redirect_uris": [CALLBACK]}))
        client, _ = signed_in
        connection = OAuthConnection.objects.get()
        assert client.delete(f"{LIST}{connection.pk}/").status_code == 403
        assert OAuthConnection.objects.get().revoked_at is None

    def test_a_personal_key_cannot_approve_anything_or_see_connections(self, member, params):
        key = services.create_token(member, name="Laptop", scope="read_write").secret
        client = APIClient()
        header = {"HTTP_AUTHORIZATION": f"Bearer {key}"}
        assert client.get(URL, params, **header).status_code == 401
        post = {**params, "decision": "allow", "scope_choice": "read_write"}
        assert client.post(URL, post, format="json", **header).status_code == 401
        assert client.get(LIST, **header).status_code == 401
        assert not OAuthCode.objects.exists()

    def test_an_assistants_own_token_cannot_widen_itself(self, member, params):
        client_obj = oauth.register_client({"redirect_uris": [CALLBACK]})
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        asked = oauth.parse_authorization_request(
            {
                "client_id": client_obj.client_id,
                "redirect_uri": CALLBACK,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        code = query_of(oauth.approve(member, asked, "read"))["code"]
        grant = oauth.exchange_code(
            client_id=client_obj.client_id,
            code=code,
            redirect_uri=CALLBACK,
            code_verifier=verifier,
        )
        client = APIClient()
        header = {"HTTP_AUTHORIZATION": f"Bearer {grant.access_token}"}
        post = {**params, "decision": "allow", "scope_choice": "read_write"}
        assert client.post(URL, post, format="json", **header).status_code == 401
        assert client.get(LIST, **header).status_code == 401
        assert (
            client.delete(f"{LIST}{OAuthConnection.objects.get().pk}/", **header).status_code == 401
        )
        assert OAuthConnection.objects.get().revoked_at is None


# --- The person's connections ------------------------------------------------------------------
class TestConnections:
    def test_the_list_shows_what_the_person_needs_and_never_a_token(self, signed_in, member):
        _approve_and_trade(
            member, oauth.register_client({"client_name": "Claude", "redirect_uris": [CALLBACK]})
        )
        rows = signed_in[0].get(LIST).json()
        assert isinstance(rows, list) and len(rows) == 1
        connection = OAuthConnection.objects.get()
        assert set(rows[0]) == {
            "id",
            "name",
            "prefix",
            "scope",
            "status",
            "created_at",
            "expires_at",
            "last_used_at",
        }
        assert rows[0]["name"] == "Claude"
        assert rows[0]["prefix"] == connection.prefix
        assert (rows[0]["scope"], rows[0]["status"]) == ("read", "active")
        assert rows[0]["last_used_at"] is None
        assert "lt_" not in str(rows)

    def test_it_lists_only_this_persons_working_connections_newest_first(
        self, signed_in, member, staff
    ):
        first = oauth.register_client({"client_name": "First", "redirect_uris": [CALLBACK]})
        second = oauth.register_client({"client_name": "Second", "redirect_uris": [CALLBACK]})
        gone = oauth.register_client({"client_name": "Gone", "redirect_uris": [CALLBACK]})
        for client in (first, gone, second):
            _approve_and_trade(member, client)
        _approve_and_trade(
            staff, oauth.register_client({"client_name": "Staff's", "redirect_uris": [CALLBACK]})
        )
        oauth.disconnect(OAuthConnection.objects.get(client=gone), member)
        names = [row["name"] for row in signed_in[0].get(LIST).json()]
        assert names == ["Second", "First"]

    def test_disconnecting_ends_it_and_is_audited(self, signed_in, member):
        _approve_and_trade(
            member, oauth.register_client({"client_name": "Claude", "redirect_uris": [CALLBACK]})
        )
        connection = OAuthConnection.objects.get()
        client, csrf = signed_in
        assert client.delete(f"{LIST}{connection.pk}/", HTTP_X_CSRFTOKEN=csrf).status_code == 204
        assert OAuthConnection.objects.get().revoked_at is not None
        assert client.get(LIST).json() == []
        entry = AuditEntry.objects.get(action="oauth.disconnected")
        assert entry.actor == member and "Claude" in entry.summary

    def test_it_is_fine_to_do_it_twice(self, signed_in, member):
        _approve_and_trade(member, oauth.register_client({"redirect_uris": [CALLBACK]}))
        connection = OAuthConnection.objects.get()
        client, csrf = signed_in
        for _ in range(2):
            assert (
                client.delete(f"{LIST}{connection.pk}/", HTTP_X_CSRFTOKEN=csrf).status_code == 204
            )
        assert AuditEntry.objects.filter(action="oauth.disconnected").count() == 1

    def test_someone_elses_connection_is_a_404_and_is_left_alone(self, signed_in, staff):
        _approve_and_trade(staff, oauth.register_client({"redirect_uris": [CALLBACK]}))
        theirs = OAuthConnection.objects.get()
        client, csrf = signed_in
        assert client.delete(f"{LIST}{theirs.pk}/", HTTP_X_CSRFTOKEN=csrf).status_code == 404
        assert client.delete(f"{LIST}99999/", HTTP_X_CSRFTOKEN=csrf).status_code == 404
        assert OAuthConnection.objects.get().revoked_at is None

    def test_only_list_and_delete_are_allowed(self, signed_in, member):
        # a verb with no entry in `permission_map` is denied, so none can leak
        # (backend/AGENTS.md, Conventions to follow)
        _approve_and_trade(member, oauth.register_client({"redirect_uris": [CALLBACK]}))
        one = f"{LIST}{OAuthConnection.objects.get().pk}/"
        client, csrf = signed_in
        sent = {"format": "json", "HTTP_X_CSRFTOKEN": csrf}
        assert client.post(LIST, {}, **sent).status_code == 403
        assert client.get(one).status_code == 403
        assert client.patch(one, {"scope": "read_write"}, **sent).status_code == 403
        assert client.put(one, {"scope": "read_write"}, **sent).status_code == 403
        assert OAuthConnection.objects.get().scope == "read"

    def test_the_ten_personal_keys_limit_ignores_connections_and_the_key_list_hides_them(
        self, signed_in, member
    ):
        _approve_and_trade(member, oauth.register_client({"redirect_uris": [CALLBACK]}))
        assert signed_in[0].get("/api/v1/me/tokens/").json() == []
        for number in range(services.MAX_ACTIVE_TOKENS):
            services.create_token(member, name=f"Key {number}")
        assert len(signed_in[0].get("/api/v1/me/tokens/").json()) == services.MAX_ACTIVE_TOKENS
