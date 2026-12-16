"""The OAuth endpoints an assistant calls, and the whole sign-in as an assistant meets it.

`apps/accounts/tests/test_oauth.py` holds every rule; this goes through the URL configuration and
checks what a client actually sees: the discovery documents (RFC 9728 and RFC 8414), registration
(RFC 7591), the token endpoint's request and response shapes (RFC 6749), revocation (RFC 7009), the
kill switch, and then one complete journey: a `401`, discovery, registration, the person's consent
in a signed-in browser with CSRF on, the code traded for tokens, the MCP endpoint used with the
token, renewal, and the access ending when the person disconnects.
"""

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from django.test import Client
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIClient

from apps.accounts import oauth, tokens
from apps.accounts.models import OAuthCode, OAuthConnection
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee
from apps.loans.models import Loan
from apps.mcp.tests.conftest import modern

pytestmark = pytest.mark.django_db

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
FORM = "application/x-www-form-urlencoded"
WHOAMI = modern("tools/call", {"name": "whoami", "arguments": {}})


def pkce():
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def post_json(path, payload, client=None, **extra):
    return (client or Client()).post(
        path, data=json.dumps(payload), content_type="application/json", **extra
    )


def post_form(path, fields, client=None):
    return (client or Client()).post(path, data=urlencode(fields), content_type=FORM)


def register(client=None, **overrides):
    body = {"client_name": "Claude", "redirect_uris": [CALLBACK], **overrides}
    response = post_json("/api/oauth/register", body, client)
    assert response.status_code == 201, response.content
    return response.json()


def browser(user):
    """A signed-in browser with CSRF checks on, as the SPA is: returns (client, csrf_token)."""
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(user)
    client.get("/api/auth/me")
    return client, client.cookies["csrftoken"].value


def consent(user, client_id, challenge, scope_choice="read", decision="allow", **overrides):
    """The person answers on the consent screen. Returns the address the browser is sent to."""
    http, csrf = browser(user)
    params = {
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        **overrides,
    }
    response = http.post(
        "/api/v1/oauth/authorization/",
        {**params, "decision": decision, "scope_choice": scope_choice},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert response.status_code == 200, response.content
    return response.json()["redirect_url"]


def query_of(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def sign_in(user, scope_choice="read"):
    """The whole journey short of MCP: register, consent, trade the code. Returns the token
    response, the client id and the verifier."""
    client_id = register()["client_id"]
    verifier, challenge = pkce()
    code = query_of(consent(user, client_id, challenge, scope_choice))["code"]
    response = post_form(
        "/api/oauth/token",
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        },
    )
    assert response.status_code == 200, response.content
    return response.json(), client_id, verifier


# --- Discovery -----------------------------------------------------------------------------------
class TestDiscovery:
    @pytest.fixture(autouse=True)
    def _base(self, settings):
        settings.PUBLIC_BASE_URL = "https://tracker.example.org"

    @pytest.mark.parametrize(
        "path",
        [
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/api/mcp",
        ],
    )
    def test_the_protected_resource_names_the_endpoint_and_who_signs_people_in(self, path):
        response = Client().get(path)
        assert response.status_code == 200
        assert response["Content-Type"].startswith("application/json")
        assert response.json() == {
            "resource": "https://tracker.example.org/api/mcp",
            "resource_name": "NTUSU Logistics Tracker",
            "authorization_servers": ["https://tracker.example.org"],
            "bearer_methods_supported": ["header"],
            "scopes_supported": ["mcp:read", "mcp:act"],
        }

    def test_the_authorization_server_says_where_everything_is(self):
        response = Client().get("/.well-known/oauth-authorization-server")
        assert response.status_code == 200
        document = response.json()
        base = "https://tracker.example.org"
        assert document["issuer"] == base
        assert document["authorization_endpoint"] == f"{base}/oauth/authorize"
        assert document["token_endpoint"] == f"{base}/api/oauth/token"
        assert document["registration_endpoint"] == f"{base}/api/oauth/register"
        assert document["revocation_endpoint"] == f"{base}/api/oauth/revoke"
        assert document["code_challenge_methods_supported"] == ["S256"]
        assert document["token_endpoint_auth_methods_supported"] == ["none"]
        assert document["grant_types_supported"] == ["authorization_code", "refresh_token"]
        assert document["response_types_supported"] == ["code"]
        assert document["authorization_response_iss_parameter_supported"] is True
        assert document["scopes_supported"] == ["mcp:read", "mcp:act"]

    def test_the_documents_are_public_and_cacheable_for_a_few_minutes(self):
        for path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-authorization-server",
        ):
            response = Client().get(path)
            assert response["Cache-Control"] == "public, max-age=300"
            assert Client().head(path).status_code == 200

    def test_the_authorization_page_is_a_page_of_the_web_app(self):
        document = Client().get("/.well-known/oauth-authorization-server").json()
        assert urlsplit(document["authorization_endpoint"]).path == "/oauth/authorize"

    @pytest.mark.parametrize(
        "path",
        ["/.well-known/oauth-protected-resource", "/.well-known/oauth-authorization-server"],
    )
    def test_only_get_and_head(self, path):
        response = Client().post(path, data="{}", content_type="application/json")
        assert response.status_code == 405
        assert response["Allow"] == "GET"

    def test_the_401_of_the_endpoint_points_at_the_document(self):
        response = Client().post(
            "/api/mcp", data=json.dumps(WHOAMI), content_type="application/json"
        )
        assert response.status_code == 401
        challenge = response["WWW-Authenticate"]
        assert challenge.startswith('Bearer realm="logistics-tracker"')
        assert (
            'resource_metadata="https://tracker.example.org/.well-known/oauth-protected-resource'
            '/api/mcp"'
        ) in challenge
        pointed_at = challenge.split('resource_metadata="')[1].split('"')[0]
        assert Client().get(urlsplit(pointed_at).path).status_code == 200

    def test_everything_is_off_with_the_endpoint(self, settings):
        settings.MCP_ENABLED = False
        for path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/api/mcp",
            "/.well-known/oauth-authorization-server",
        ):
            assert Client().get(path).status_code == 404
        for path in ("/api/oauth/register", "/api/oauth/token", "/api/oauth/revoke"):
            assert post_json(path, {}).status_code == 404
            assert Client().get(path).status_code == 404


# --- Registration --------------------------------------------------------------------------------
class TestRegistration:
    def test_a_registration_answers_with_the_client_id_and_what_was_kept(self):
        body = register(
            client_name="Claude",
            redirect_uris=[CALLBACK],
            grant_types=["authorization_code", "refresh_token"],
            token_endpoint_auth_method="none",
        )
        assert len(body["client_id"]) >= 30
        assert body["client_name"] == "Claude"
        assert body["redirect_uris"] == [CALLBACK]
        assert body["token_endpoint_auth_method"] == "none"
        assert "client_secret" not in body
        assert isinstance(body["client_id_issued_at"], int)

    def test_the_answer_is_never_cached(self):
        response = post_json("/api/oauth/register", {"redirect_uris": [CALLBACK]})
        assert response["Cache-Control"] == "no-store"

    @pytest.mark.parametrize(
        ("body", "error"),
        [
            ({}, "invalid_redirect_uri"),
            ({"redirect_uris": []}, "invalid_redirect_uri"),
            ({"redirect_uris": ["http://evil.example/cb"]}, "invalid_redirect_uri"),
            ({"redirect_uris": ["javascript:alert(1)"]}, "invalid_redirect_uri"),
            (
                {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "client_secret_basic"},
                "invalid_client_metadata",
            ),
            ({"redirect_uris": [CALLBACK], "grant_types": ["implicit"]}, "invalid_client_metadata"),
        ],
    )
    def test_refusals_use_the_oauth_error_shape(self, body, error):
        response = post_json("/api/oauth/register", body)
        assert response.status_code == 400
        assert response.json()["error"] == error
        assert response.json()["error_description"]

    @pytest.mark.parametrize("raw", [b"not json", b"[]", b'"x"', b"\xff\xfe", b"[" * 5000])
    def test_a_body_that_is_not_a_json_object_is_refused(self, raw):
        response = Client().post("/api/oauth/register", data=raw, content_type="application/json")
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_client_metadata"

    def test_an_empty_body_is_refused(self):
        response = Client().post(
            "/api/oauth/register", data=b"", content_type="application/json", CONTENT_LENGTH="0"
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_client_metadata"

    def test_a_big_body_is_refused_before_it_is_read(self):
        response = Client().post(
            "/api/oauth/register", data=b"{" + b" " * 20_000, content_type="application/json"
        )
        assert response.status_code == 413

    @pytest.mark.parametrize(
        "path", ["/api/oauth/register", "/api/oauth/token", "/api/oauth/revoke"]
    )
    @pytest.mark.parametrize("digits", [11, 4301, 5000])
    def test_a_length_of_a_great_many_digits_is_a_413_not_a_500(self, path, digits):
        """`int()` refuses a string of more than 4300 digits (`ValueError`): the endpoints are open
        to anyone, so that was a 500 for an unauthenticated request."""
        response = Client().post(
            path, data=b"{}", content_type="application/json", CONTENT_LENGTH="9" * digits
        )
        assert response.status_code == 413
        assert response.json()["error"] == "invalid_request"

    def test_a_body_without_a_length_is_refused(self):
        response = Client().post(
            "/api/oauth/register",
            data=b"{}",
            content_type="application/json",
            CONTENT_LENGTH="",
        )
        assert response.status_code == 411

    def test_only_post(self):
        response = Client().get("/api/oauth/register")
        assert response.status_code == 405
        assert response["Allow"] == "POST"

    def test_it_needs_no_cookie_and_no_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        assert (
            post_json("/api/oauth/register", {"redirect_uris": [CALLBACK]}, client).status_code
            == 201
        )

    def test_a_flood_is_slowed_down_for_everybody(self, monkeypatch):
        from apps.mcp import oauth_views

        monkeypatch.setattr(oauth_views, "REGISTRATIONS_PER_MINUTE", 3)
        for _ in range(3):
            assert (
                post_json("/api/oauth/register", {"redirect_uris": [CALLBACK]}).status_code == 201
            )
        refused = post_json("/api/oauth/register", {"redirect_uris": [CALLBACK]})
        assert refused.status_code == 429
        assert refused.json()["error"] == "temporarily_unavailable"
        assert int(refused["Retry-After"]) >= 1


# --- The token endpoint --------------------------------------------------------------------------
class TestTokenEndpoint:
    def test_the_answer_has_the_standard_fields_and_is_never_cached(self, member):
        grant, _, _ = sign_in(member)
        assert set(grant) == {"access_token", "token_type", "expires_in", "refresh_token", "scope"}
        assert grant["token_type"] == "Bearer"
        assert grant["expires_in"] == 3600
        assert grant["scope"] == "mcp:read"
        assert tokens.has_token_format(grant["access_token"])

    def test_headers_forbid_caching(self, member):
        client_id = register()["client_id"]
        verifier, challenge = pkce()
        code = query_of(consent(member, client_id, challenge))["code"]
        response = post_form(
            "/api/oauth/token",
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": CALLBACK,
                "code_verifier": verifier,
            },
        )
        assert response["Cache-Control"] == "no-store"
        assert response["Pragma"] == "no-cache"

    def test_the_scope_is_what_the_person_chose(self, member):
        grant, _, _ = sign_in(member, "read_write")
        assert grant["scope"] == "mcp:read mcp:act"

    @pytest.mark.parametrize("grant_type", ["", "password", "client_credentials", "implicit"])
    def test_other_grants_are_not_supported(self, grant_type):
        response = post_form("/api/oauth/token", {"grant_type": grant_type})
        assert response.status_code == 400
        assert response.json()["error"] == "unsupported_grant_type"

    def test_a_bad_code_is_invalid_grant_with_no_detail_about_which_part(self):
        client_id = register()["client_id"]
        response = post_form(
            "/api/oauth/token",
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": tokens.CODE_PREFIX + "x" * 43,
                "redirect_uri": CALLBACK,
                "code_verifier": "v" * 50,
            },
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"

    def test_an_unknown_client_is_invalid_client(self):
        response = post_form(
            "/api/oauth/token",
            {"grant_type": "refresh_token", "client_id": "nope", "refresh_token": "x"},
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"
        response = post_form(
            "/api/oauth/token",
            {
                "grant_type": "authorization_code",
                "client_id": "nope",
                "code": "x",
                "redirect_uri": CALLBACK,
                "code_verifier": "v",
            },
        )
        assert response.json()["error"] == "invalid_client"

    def test_the_code_works_once_and_the_second_try_ends_the_connection(self, member):
        client_id = register()["client_id"]
        verifier, challenge = pkce()
        code = query_of(consent(member, client_id, challenge))["code"]
        fields = {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        }
        first = post_form("/api/oauth/token", fields)
        assert first.status_code == 200
        second = post_form("/api/oauth/token", fields)
        assert second.status_code == 400 and second.json()["error"] == "invalid_grant"
        assert OAuthConnection.objects.get().revoked_at is not None  # the refusal was committed

    def test_a_wrong_verifier_burns_the_code_and_the_burn_is_committed(self, member):
        client_id = register()["client_id"]
        verifier, challenge = pkce()
        code = query_of(consent(member, client_id, challenge))["code"]
        fields = {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": pkce()[0],
        }
        assert post_form("/api/oauth/token", fields).status_code == 400
        right = {**fields, "code_verifier": verifier}
        again = post_form("/api/oauth/token", right)
        assert again.status_code == 400 and "already been used" in again.json()["error_description"]

    def test_refreshing_through_the_endpoint_and_a_copied_token_ends_it_all(self, member):
        grant, client_id, _ = sign_in(member)
        renewed = post_form(
            "/api/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": grant["refresh_token"],
            },
        )
        assert renewed.status_code == 200
        fresh = renewed.json()
        assert fresh["refresh_token"] != grant["refresh_token"]
        with freeze_time(timezone.now() + oauth.REFRESH_RETRY_GRACE + timedelta(seconds=1)):
            replay = post_form(
                "/api/oauth/token",
                {
                    "grant_type": "refresh_token",
                    "client_id": client_id,
                    "refresh_token": grant["refresh_token"],
                },
            )
        assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
        after = post_form(
            "/api/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": fresh["refresh_token"],
            },
        )
        assert after.status_code == 400  # the connection was revoked by the replay
        assert Client().post("/api/mcp", **_call(fresh["access_token"])).status_code == 401

    def test_a_refresh_that_is_asked_for_again_straight_away_is_answered_not_revoked(self, member):
        grant, client_id, _ = sign_in(member)
        fields = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": grant["refresh_token"],
        }
        lost = post_form("/api/oauth/token", fields)  # the answer the client never saw
        retry = post_form("/api/oauth/token", fields)  # so it asks again
        assert lost.status_code == retry.status_code == 200
        assert retry.json()["refresh_token"] != lost.json()["refresh_token"]
        for answer in (lost.json(), retry.json()):  # and whichever it kept is good
            assert Client().post("/api/mcp", **_call(answer["access_token"])).status_code == 200
        assert OAuthConnection.objects.get().revoked_at is None

    def test_a_form_without_a_length_or_too_big_is_refused(self):
        assert (
            Client()
            .post("/api/oauth/token", data=b"x", content_type=FORM, CONTENT_LENGTH="")
            .status_code
            == 411
        )
        big = urlencode({"grant_type": "x" * 20_000})
        assert Client().post("/api/oauth/token", data=big, content_type=FORM).status_code == 413

    def test_only_post(self):
        response = Client().get("/api/oauth/token")
        assert response.status_code == 405 and response["Allow"] == "POST"

    def test_it_needs_no_cookie_and_no_csrf_token(self, member):
        client = Client(enforce_csrf_checks=True)
        response = post_form("/api/oauth/token", {"grant_type": "authorization_code"}, client)
        assert response.status_code == 400  # a refusal of the request, not of the missing token

    def test_nothing_secret_is_logged(self, member, caplog):
        caplog.set_level("DEBUG")
        grant, client_id, verifier = sign_in(member)
        post_form(
            "/api/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": "lt_rft_" + "z" * 43,
            },
        )
        logged = caplog.text
        assert grant["access_token"] not in logged and grant["refresh_token"] not in logged
        assert verifier not in logged


def _call(secret, message=WHOAMI):
    return {
        "data": json.dumps(message),
        "content_type": "application/json",
        "HTTP_AUTHORIZATION": f"Bearer {secret}",
        "HTTP_MCP_PROTOCOL_VERSION": "2026-07-28",
        "HTTP_MCP_METHOD": message["method"],
        "HTTP_MCP_NAME": message["params"]["name"],
    }


# --- Revocation ----------------------------------------------------------------------------------
class TestRevocation:
    def test_it_answers_the_same_whatever_was_sent(self, member):
        grant, client_id, _ = sign_in(member)
        for token in (grant["access_token"], "lt_pat_" + "q" * 43, "", "garbage"):
            response = post_form("/api/oauth/revoke", {"token": token, "client_id": client_id})
            assert response.status_code == 200 and response.json() == {}

    @pytest.mark.parametrize("use", ["access_token", "refresh_token"])
    def test_revoking_either_token_ends_the_connection(self, member, use):
        grant, client_id, _ = sign_in(member)
        post_form("/api/oauth/revoke", {"token": grant[use], "client_id": client_id})
        assert Client().post("/api/mcp", **_call(grant["access_token"])).status_code == 401
        assert OAuthConnection.objects.get().revoked_at is not None

    def test_not_for_another_client(self, member):
        grant, _, _ = sign_in(member)
        other = register(client_name="Other")["client_id"]
        post_form("/api/oauth/revoke", {"token": grant["access_token"], "client_id": other})
        assert Client().post("/api/mcp", **_call(grant["access_token"])).status_code == 200

    def test_only_post(self):
        assert Client().get("/api/oauth/revoke").status_code == 405


# --- The whole journey ---------------------------------------------------------------------------
class TestTheWholeJourney:
    def test_from_a_401_to_a_working_assistant_and_back_to_nothing(self, member):
        # 1. The assistant is turned away and told where to look.
        refused = Client().post("/api/mcp", **{**_call("x"), "HTTP_AUTHORIZATION": ""})
        assert refused.status_code == 401
        assert "resource_metadata=" in refused["WWW-Authenticate"]

        # 2. It reads the documents, registers, and sends the person to the consent page.
        resource = Client().get("/.well-known/oauth-protected-resource/api/mcp").json()
        server = Client().get("/.well-known/oauth-authorization-server").json()
        assert resource["authorization_servers"] == [server["issuer"]]
        client_id = register(client_name="Claude")["client_id"]
        verifier, challenge = pkce()
        params = {
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "mcp:read mcp:act",
            "state": "journey",
            "resource": resource["resource"],
        }

        # 3. The person's browser asks what this is, then allows it, choosing read only.
        http, csrf = browser(member)
        seen = http.get("/api/v1/oauth/authorization/", params)
        assert seen.status_code == 200
        assert seen.json()["client"] == {"name": "Claude"}
        assert seen.json()["asked_to_act"] is True
        answer = http.post(
            "/api/v1/oauth/authorization/",
            {**params, "decision": "allow", "scope_choice": "read"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        back = query_of(answer.json()["redirect_url"])
        assert back["state"] == "journey" and back["iss"] == server["issuer"]

        # 4. The assistant trades the code and uses what it gets.
        grant = post_form(
            "/api/oauth/token",
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": back["code"],
                "redirect_uri": CALLBACK,
                "code_verifier": verifier,
                "resource": resource["resource"],
            },
        ).json()
        reply = Client().post("/api/mcp", **_call(grant["access_token"]))
        assert reply.status_code == 200
        who = reply.json()["result"]["structuredContent"]
        assert who["user"]["email"] == member.email
        assert who["access_key"]["scope"] == "read"
        assert who["access_key"]["name"] == "Claude"

        # 5. It renews itself and carries on.
        renewed = post_form(
            "/api/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": grant["refresh_token"],
            },
        ).json()
        assert Client().post("/api/mcp", **_call(renewed["access_token"])).status_code == 200

        # 6. The person disconnects it on their profile page, and it is over.
        listed = http.get("/api/v1/me/connections/").json()
        assert [row["name"] for row in listed] == ["Claude"]
        assert (
            http.delete(
                f"/api/v1/me/connections/{listed[0]['id']}/", HTTP_X_CSRFTOKEN=csrf
            ).status_code
            == 204
        )
        assert Client().post("/api/mcp", **_call(renewed["access_token"])).status_code == 401
        assert Client().post("/api/mcp", **_call(grant["access_token"])).status_code == 401
        again = post_form(
            "/api/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": renewed["refresh_token"],
            },
        )
        assert again.status_code == 400

    def test_what_the_person_chose_is_what_the_assistant_gets(self, staff, mcp):
        read, _, _ = sign_in(staff, "read")
        act, _, _ = sign_in(staff, "read_write")
        act_tools = {
            t["name"] for t in mcp(act["access_token"], modern("tools/list")).result["tools"]
        }
        read_tools = {
            t["name"] for t in mcp(read["access_token"], modern("tools/list")).result["tools"]
        }
        assert {"approve_loan", "request_loan", "issue_loan"} <= act_tools
        assert not {"approve_loan", "request_loan", "issue_loan"} & read_tools
        assert read_tools < act_tools

    def test_an_action_a_read_only_connection_attempts_is_refused_and_changes_nothing(
        self, member, mcp, make_item, seeded
    ):
        grant, _, _ = sign_in(member, "read")
        reply = mcp(
            grant["access_token"],
            modern(
                "tools/call",
                {"name": "request_loan", "arguments": {"committee_id": 1}},
            ),
        )
        assert reply.status == 200
        assert reply.result["isError"] is True
        assert reply.structured["error"]["code"] == "forbidden"
        assert not Loan.objects.exists()

    def test_a_change_made_through_a_connection_is_audited_with_its_label(
        self, member, mcp, make_item, today
    ):
        item = make_item("Stool", owned=5)
        grant, _, _ = sign_in(member, "read_write")
        committee = member.committees.first() or Committee.objects.get(name="WIC")
        reply = mcp(
            grant["access_token"],
            modern(
                "tools/call",
                {
                    "name": "request_loan",
                    "arguments": {
                        "committee_id": committee.pk,
                        "contact_name": "Wendy",
                        "needed_from": (today + timedelta(days=1)).isoformat(),
                        "due_date": (today + timedelta(days=2)).isoformat(),
                        "lines": [{"item_id": item.pk, "qty": 1}],
                    },
                },
            ),
        )
        assert reply.result["isError"] is False, reply.result
        connection = OAuthConnection.objects.get()
        entry = AuditEntry.objects.get(action="loan.requested")
        assert entry.actor == member
        assert entry.via == f"MCP: Claude ({connection.prefix})"

    def test_the_label_is_the_same_before_and_after_renewal(self, member):
        grant, client_id, _ = sign_in(member)
        post_form(
            "/api/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": grant["refresh_token"],
            },
        )
        prefixes = set(OAuthConnection.objects.get().access_tokens.values_list("prefix", flat=True))
        assert prefixes == {OAuthConnection.objects.get().prefix}

    def test_a_request_for_another_server_is_refused_without_a_code(self, member):
        client_id = register()["client_id"]
        _, challenge = pkce()
        http, csrf = browser(member)
        response = http.post(
            "/api/v1/oauth/authorization/",
            {
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": "https://somewhere-else.example/api/mcp",
                "decision": "allow",
                "scope_choice": "read",
            },
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_target"
        assert "error=invalid_target" in response.json()["return_url"]
        assert not OAuthCode.objects.exists()
