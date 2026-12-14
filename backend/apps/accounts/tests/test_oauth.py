"""OAuth sign-in for assistants (`apps.accounts.oauth`): the rules, without HTTP.

The protocol endpoints and the consent API are covered in `apps/mcp/tests/test_oauth_http.py` and
`test_oauth_api.py`; this is every rule they lean on: what may register, what a request must say,
that a code works once, that a copied refresh token ends the connection, and that what comes out is
an ordinary access token with the owner's current permissions.
"""

import base64
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts import oauth, services, tokens
from apps.accounts.models import (
    AccessToken,
    OAuthClient,
    OAuthCode,
    OAuthConnection,
    Role,
)
from apps.audit.models import AuditEntry
from apps.core.exceptions import Conflict, DomainError

pytestmark = pytest.mark.django_db

CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def register(name="Claude", uris=(CALLBACK,), **extra) -> OAuthClient:
    return oauth.register_client({"client_name": name, "redirect_uris": list(uris), **extra})


def query_of(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def request_for(client, challenge, **overrides):
    params = {
        "client_id": client.client_id,
        "redirect_uri": client.redirect_uris[0],
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "abc123",
        **overrides,
    }
    return oauth.parse_authorization_request(params)


def connect(user, client=None, scope="read"):
    """Run the whole sign-in for `user` and return (grant, verifier, client)."""
    client = client or register()
    verifier, challenge = pkce()
    asked = request_for(client, challenge)
    code = query_of(oauth.approve(user, asked, scope))["code"]
    grant = oauth.exchange_code(
        client_id=client.client_id,
        code=code,
        redirect_uri=asked.redirect_uri,
        code_verifier=verifier,
    )
    return grant, verifier, client


# --- Registration -------------------------------------------------------------------------------
class TestRegistration:
    def test_keeps_the_name_and_where_to_send_people_back_to(self):
        client = register("Claude", [CALLBACK, "http://localhost:6274/oauth/callback"])
        assert client.name == "Claude"
        assert client.redirect_uris == [CALLBACK, "http://localhost:6274/oauth/callback"]
        assert len(client.client_id) >= 30

    def test_every_registration_is_a_new_client(self):
        assert register().client_id != register().client_id

    @pytest.mark.parametrize(
        ("given", "kept"),
        [
            ("  Claude \n Desktop  ", "Claude Desktop"),
            ("Evil\x00\x07 Bot", "Evil Bot"),
            ("x" * 100, "x" * 60),
            ("", oauth.DEFAULT_CLIENT_NAME),
            ("   ", oauth.DEFAULT_CLIENT_NAME),
            (None, oauth.DEFAULT_CLIENT_NAME),
            (123, oauth.DEFAULT_CLIENT_NAME),
            ("bad \ud800 surrogate", "bad surrogate"),
        ],
    )
    def test_the_name_is_made_readable(self, given, kept):
        assert register(given).name == kept

    @pytest.mark.parametrize(
        "uri",
        [
            "https://claude.ai/api/mcp/auth_callback",
            "https://example.com:8443/cb?x=1",
            "http://localhost:3000/callback",
            "http://127.0.0.1:33418/",
            "http://[::1]:9000/cb",
            "cursor://anysphere.cursor-retrieval/oauth/user-x/callback",
            "vscode://ms-vscode.mcp/cb",
        ],
    )
    def test_accepts_places_an_assistant_may_really_listen(self, uri):
        assert register(uris=[uri]).redirect_uris == [uri]

    @pytest.mark.parametrize(
        "uri",
        [
            "http://example.com/cb",  # plain http, and not this computer
            "http://192.168.1.5/cb",
            "javascript:alert(1)",
            "data:text/html,<script>",
            "file:///etc/passwd",
            "ftp://example.com/x",
            "https://claude.ai/cb#fragment",
            "https://user:secret@claude.ai/cb",
            "https://",
            "claude.ai/cb",
            "/cb",
            "",
            "https://claude.ai/cb with a space",
            "https://claude.ai/\x00cb",
            "https://claude.ai:notaport/cb",
            "https://claude.ai/" + "a" * 600,
            "cursor:",
            5,
            None,
        ],
    )
    def test_refuses_anywhere_a_person_could_be_sent_to_harm(self, uri):
        with pytest.raises(oauth.OAuthError) as raised:
            register(uris=[uri])
        assert raised.value.error == "invalid_redirect_uri"

    def test_needs_at_least_one_and_at_most_five_addresses(self):
        for uris in ([], "https://claude.ai/cb", None):
            with pytest.raises(oauth.OAuthError):
                oauth.register_client({"redirect_uris": uris})
        many = [f"https://claude.ai/cb{n}" for n in range(6)]
        with pytest.raises(oauth.OAuthError):
            register(uris=many)
        assert len(register(uris=many[:5]).redirect_uris) == 5

    def test_repeated_addresses_are_kept_once(self):
        assert register(uris=[CALLBACK, CALLBACK]).redirect_uris == [CALLBACK]

    @pytest.mark.parametrize(
        "extra",
        [
            {"token_endpoint_auth_method": "client_secret_post"},
            {"grant_types": ["client_credentials"]},
            {"grant_types": ["refresh_token"]},
            {"grant_types": "authorization_code"},
            {"response_types": ["token"]},
        ],
    )
    def test_only_public_clients_that_use_the_code_flow(self, extra):
        with pytest.raises(oauth.OAuthError) as raised:
            register(**extra)
        assert raised.value.error == "invalid_client_metadata"

    def test_asking_for_the_flows_it_will_use_is_fine(self):
        register(
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            logo_uri="https://claude.ai/logo.png",  # details that do not matter are ignored
        )

    def test_a_client_nobody_approved_is_forgotten_after_half_a_day_but_a_used_one_is_kept(
        self, member
    ):
        stale, used = register("Stale"), connect(member)[2]
        recent = register("Recent")
        OAuthClient.objects.filter(pk__in=[stale.pk, used.pk]).update(
            created_at=timezone.now() - oauth.UNAPPROVED_CLIENT_LIFETIME - timedelta(minutes=1)
        )
        register("Fresh")
        assert set(OAuthClient.objects.values_list("name", flat=True)) == {
            used.name,
            recent.name,
            "Fresh",
        }
        assert not OAuthClient.objects.filter(pk=stale.pk).exists()

    def test_a_client_whose_connection_was_ended_is_still_never_removed(self, member):
        _, _, client = connect(member)
        connection = OAuthConnection.objects.get()
        oauth.disconnect(connection, member)
        OAuthClient.objects.update(created_at=timezone.now() - timedelta(days=400))
        register("Fresh")
        assert OAuthClient.objects.filter(pk=client.pk).exists()


def fill_with_junk(count, *, start=None):
    """`count` clients nobody approved, oldest first (a minute apart, ending an hour ago unless
    `start` says where they begin)."""
    start = start or timezone.now() - timedelta(minutes=count) - timedelta(hours=1)
    return OAuthClient.objects.bulk_create(
        OAuthClient(
            client_id=f"junk-{number}-{secrets.token_hex(4)}",
            name=f"Junk {number}",
            redirect_uris=[CALLBACK],
            created_at=start + timedelta(minutes=number),
        )
        for number in range(count)
    )


class TestARegistrationFloodCannotLockOthersOut:
    @pytest.fixture(autouse=True)
    def a_small_table(self, monkeypatch):
        monkeypatch.setattr(oauth, "MAX_CLIENTS", 10)

    def test_a_full_table_of_junk_still_admits_a_new_registration(self):
        junk = fill_with_junk(10)
        client = register("Real")
        assert OAuthClient.objects.count() == 10  # room was made, not added to
        assert OAuthClient.objects.filter(pk=client.pk).exists()
        assert not OAuthClient.objects.filter(pk=junk[0].pk).exists()  # the oldest went
        assert OAuthClient.objects.filter(pk=junk[1].pk).exists()

    def test_it_goes_on_working_registration_after_registration(self):
        fill_with_junk(10)
        names = [register(f"Real {number}").name for number in range(25)]
        assert OAuthClient.objects.count() == 10
        assert set(names[-10:]) <= set(OAuthClient.objects.values_list("name", flat=True))

    def test_a_connected_client_survives_and_so_does_one_with_a_code_in_flight(self, member):
        connected = connect(member)[2]
        in_flight = register("Mid-approval")
        oauth.approve(member, request_for(in_flight, pkce()[1]), "read")  # code not yet traded
        OAuthClient.objects.filter(pk__in=[connected.pk, in_flight.pk]).update(
            created_at=timezone.now() - timedelta(days=400)  # the oldest of all
        )
        fill_with_junk(8)
        register("Real")
        assert OAuthClient.objects.filter(pk=connected.pk).exists()
        assert OAuthClient.objects.filter(pk=in_flight.pk).exists()
        assert not OAuthClient.objects.filter(name="Junk 0").exists()  # junk made the room

    def test_a_client_whose_code_expired_unused_can_be_removed_again(self, member):
        abandoned = register("Abandoned")
        oauth.approve(member, request_for(abandoned, pkce()[1]), "read")
        fill_with_junk(9)
        OAuthClient.objects.filter(pk=abandoned.pk).update(
            created_at=timezone.now() - timedelta(hours=3)  # the oldest, but not yet expired
        )
        with freeze_time(timezone.now() + oauth.CODE_LIFETIME + timedelta(seconds=1)):
            register("Real")
        assert not OAuthClient.objects.filter(pk=abandoned.pk).exists()

    def test_the_answer_is_503_only_when_every_client_is_in_use(self, member):
        for number in range(10):
            connect(
                member if number == 0 else _another_user(number),
                register(f"In use {number}"),
            )
        assert OAuthClient.objects.count() == 10
        with pytest.raises(oauth.OAuthError) as raised:
            register()
        assert raised.value.status == 503 and raised.value.error == "temporarily_unavailable"
        assert OAuthClient.objects.count() == 10

    def test_the_answer_is_503_when_the_only_unapproved_clients_have_codes_in_flight(self, member):
        for number in range(10):
            client = register(f"Mid {number}")
            oauth.approve(member, request_for(client, pkce()[1]), "read")
        with pytest.raises(oauth.OAuthError) as raised:
            register()
        assert raised.value.status == 503

    def test_a_few_connected_clients_among_the_junk_do_not_stop_it(self, member):
        connect(member)
        fill_with_junk(9)
        register("Real")
        assert OAuthClient.objects.count() == 10
        assert OAuthClient.objects.filter(name="Claude").exists()


def _another_user(number):
    from apps.accounts.models import User

    role = Role.objects.get(name="Committee Member")
    return User.objects.create_user(f"person{number}@example.com", f"Person {number}", role=role)


class TestRegistrationWorkIsBounded:
    def test_expired_clients_are_cleared_a_batch_at_a_time(self, monkeypatch):
        monkeypatch.setattr(oauth, "CLIENT_CLEANUP_BATCH", 5)
        fill_with_junk(12, start=timezone.now() - timedelta(days=30))
        register("One")
        assert OAuthClient.objects.count() == 12 - 5 + 1  # five went, one came
        register("Two")
        assert OAuthClient.objects.count() == 12 - 10 + 2
        register("Three")
        assert not OAuthClient.objects.filter(name__startswith="Junk").exists()
        assert OAuthClient.objects.count() == 3

    def test_a_registration_deletes_at_most_one_batch_even_with_a_huge_backlog(self, monkeypatch):
        monkeypatch.setattr(oauth, "CLIENT_CLEANUP_BATCH", 3)
        monkeypatch.setattr(oauth, "MAX_CLIENTS", 4)
        fill_with_junk(40, start=timezone.now() - timedelta(days=30))  # far over the (lowered) cap
        with pytest.raises(oauth.OAuthError) as raised:
            register()  # 3 expired go, then 3 more are evicted: still over the cap
        assert raised.value.status == 503
        assert OAuthClient.objects.count() == 40 - 3 - 3

    def test_the_number_of_queries_does_not_depend_on_what_is_in_the_table(self, monkeypatch):
        def queries_for_one_registration():
            with CaptureQueriesContext(connection) as captured:
                register("Real")
            return len(captured)

        monkeypatch.setattr(oauth, "MAX_CLIENTS", 20)
        fill_with_junk(20)
        small = queries_for_one_registration()
        OAuthClient.objects.all().delete()
        monkeypatch.setattr(oauth, "MAX_CLIENTS", 400)
        fill_with_junk(400)
        assert queries_for_one_registration() == small


class TestApprovingAClientThatWentAway:
    def test_it_is_refused_cleanly_rather_than_failing(self, member):
        client = register("Gone")
        asked = request_for(client, pkce()[1])
        client.delete()
        with pytest.raises(DomainError) as raised:
            oauth.approve(member, asked, "read")
        assert raised.value.code == "unknown_client"
        assert OAuthCode.objects.count() == 0


class TestRedirectAddresses:
    def test_a_registered_address_must_match_exactly(self):
        client = register()
        assert oauth.redirect_uri_allowed(client, CALLBACK)
        for other in (
            CALLBACK + "/",
            CALLBACK + "?x=1",
            "https://claude.ai/other",
            "https://claude.ai:444/api/mcp/auth_callback",
            "https://evil.example/api/mcp/auth_callback",
            "http://claude.ai/api/mcp/auth_callback",
        ):
            assert not oauth.redirect_uri_allowed(client, other), other

    def test_an_address_on_this_computer_may_use_any_port_and_nothing_else_may_change(self):
        client = register(uris=["http://127.0.0.1:5000/callback"])
        assert oauth.redirect_uri_allowed(client, "http://127.0.0.1:61234/callback")
        assert not oauth.redirect_uri_allowed(client, "http://127.0.0.1:61234/other")
        assert not oauth.redirect_uri_allowed(client, "http://localhost:5000/callback")
        assert not oauth.redirect_uri_allowed(client, "https://127.0.0.1:5000/callback")

    @pytest.mark.parametrize(
        ("uri", "label"),
        [
            ("https://claude.ai/api/mcp/auth_callback", "claude.ai"),
            ("http://localhost:6274/cb", "localhost:6274"),
            ("cursor://anysphere.cursor-retrieval/x", "cursor://anysphere.cursor-retrieval"),
            ("vscode:/x", "vscode:"),
        ],
    )
    def test_it_is_shown_to_the_person_as_a_place(self, uri, label):
        assert oauth.redirect_label(uri) == label

    def test_the_answer_keeps_the_query_the_client_registered(self):
        url = oauth.redirect_url("https://x.example/cb?tenant=7", state="s", code="c")
        assert query_of(url) == {"tenant": "7", "code": "c", "state": "s", "iss": oauth.issuer()}


# --- The request the assistant sends the person to ----------------------------------------------
class TestAuthorizationRequest:
    def test_a_good_request_is_understood(self):
        client = register()
        _, challenge = pkce()
        asked = request_for(client, challenge, scope="mcp:read mcp:act nonsense")
        assert asked.client == client
        assert asked.redirect_uri == CALLBACK
        assert asked.state == "abc123"
        assert asked.requested_scopes == ("mcp:read", "mcp:act")

    def test_an_unknown_client_is_never_redirected(self):
        _, challenge = pkce()
        with pytest.raises(oauth.AuthorizationProblem) as raised:
            oauth.parse_authorization_request(
                {"client_id": "nope", "redirect_uri": CALLBACK, "code_challenge": challenge}
            )
        assert raised.value.return_url is None

    @pytest.mark.parametrize("uri", ["", "https://evil.example/cb", CALLBACK + "x"])
    def test_an_address_the_client_did_not_register_is_never_redirected(self, uri):
        client = register()
        _, challenge = pkce()
        with pytest.raises(oauth.AuthorizationProblem) as raised:
            request_for(client, challenge, redirect_uri=uri)
        assert raised.value.return_url is None

    @pytest.mark.parametrize(
        ("overrides", "error"),
        [
            ({"response_type": "token"}, "unsupported_response_type"),
            ({"response_type": ""}, "unsupported_response_type"),
            ({"code_challenge": ""}, "invalid_request"),
            ({"code_challenge": "short"}, "invalid_request"),
            ({"code_challenge_method": "plain"}, "invalid_request"),
            ({"code_challenge_method": ""}, "invalid_request"),
            ({"resource": "https://other.example/api/mcp"}, "invalid_target"),
            ({"state": "s" * 2001}, "invalid_request"),
        ],
    )
    def test_any_other_fault_is_sent_back_to_the_client_with_its_state(self, overrides, error):
        client = register()
        _, challenge = pkce()
        with pytest.raises(oauth.AuthorizationProblem) as raised:
            request_for(client, challenge, **overrides)
        assert raised.value.error == error
        sent = query_of(raised.value.return_url)
        assert sent["error"] == error
        assert sent["error_description"]
        assert raised.value.return_url.startswith(CALLBACK + "?")
        if "state" not in overrides:
            assert sent["state"] == "abc123"

    @pytest.mark.parametrize("suffix", ["", "/"])
    def test_the_resource_is_this_servers_endpoint_with_or_without_a_slash(self, suffix):
        client = register()
        _, challenge = pkce()
        request_for(client, challenge, resource=oauth.resource_url() + suffix)


class TestConsent:
    def test_saying_yes_makes_a_one_off_code_for_the_clients_own_address(self, member):
        client = register()
        _, challenge = pkce()
        url = oauth.approve(member, request_for(client, challenge), "read")
        sent = query_of(url)
        assert url.startswith(CALLBACK + "?")
        assert sent["state"] == "abc123"
        assert sent["iss"] == oauth.issuer()
        assert tokens.has_secret_format(sent["code"], tokens.CODE_PREFIX)

    def test_the_code_is_stored_only_as_a_hash(self, member):
        client = register()
        _, challenge = pkce()
        code = query_of(oauth.approve(member, request_for(client, challenge), "read"))["code"]
        row = OAuthCode.objects.get()
        assert row.code_hash == tokens.hash_token(code)
        assert code not in {str(value) for value in vars(row).values()}
        assert abs((row.expires_at - row.created_at) - oauth.CODE_LIFETIME) < timedelta(seconds=5)
        assert (row.user, row.client, row.scope) == (member, client, "read")

    def test_the_person_chooses_what_it_may_do_whatever_it_asked_for(self, member):
        grant, _, _ = connect(member, scope="read_write")
        assert grant.scope == "mcp:read mcp:act"
        grant, _, _ = connect(member, scope="read")
        assert grant.scope == "mcp:read"

    @pytest.mark.parametrize("scope", ["", "admin", "write", None])
    def test_it_is_one_of_the_two_scopes(self, member, scope):
        client = register()
        _, challenge = pkce()
        with pytest.raises(DomainError) as raised:
            oauth.approve(member, request_for(client, challenge), scope)
        assert raised.value.code == "bad_scope"
        assert not OAuthCode.objects.exists()

    def test_saying_no_tells_the_client_in_the_standard_way(self):
        client = register()
        _, challenge = pkce()
        sent = query_of(oauth.deny(request_for(client, challenge)))
        assert sent["error"] == "access_denied"
        assert sent["state"] == "abc123"
        assert "code" not in sent

    def test_ten_other_assistants_is_the_most(self, member):
        for number in range(oauth.MAX_ACTIVE_CONNECTIONS):
            connect(member, register(f"Assistant {number}"))
        client = register("One too many")
        _, challenge = pkce()
        with pytest.raises(Conflict) as raised:
            oauth.approve(member, request_for(client, challenge), "read")
        assert raised.value.code == "connection_limit"

    def test_an_assistant_that_is_already_connected_does_not_count_twice(self, member):
        clients = [register(f"Assistant {n}") for n in range(oauth.MAX_ACTIVE_CONNECTIONS)]
        for client in clients:
            connect(member, client)
        _, challenge = pkce()
        oauth.approve(member, request_for(clients[0], challenge), "read")  # replaces its own

    def test_it_says_how_many_others_and_whether_this_one_is_already_there(self, member):
        first, second = register("First"), register("Second")
        connect(member, first)
        _, challenge = pkce()
        assert oauth.connection_count(member, request_for(first, challenge)) == (0, True)
        assert oauth.connection_count(member, request_for(second, challenge)) == (1, False)


# --- Trading the code in ------------------------------------------------------------------------
class TestExchangingTheCode:
    def test_gives_an_access_token_that_the_endpoint_takes_and_a_refresh_token(self, member):
        grant, _, client = connect(member, scope="read_write")
        assert grant.expires_in == 3600
        assert tokens.has_token_format(grant.access_token)
        assert tokens.has_secret_format(grant.refresh_token, tokens.REFRESH_PREFIX)
        token, user = services.authenticate_bearer(grant.access_token)
        assert user == member
        assert (token.name, token.scope) == (client.name, "read_write")

    def test_the_connection_lasts_ninety_days_and_is_audited(self, member):
        with freeze_time("2026-12-14 10:00:00"):
            _, _, client = connect(member)
        connection = OAuthConnection.objects.get()
        assert (connection.user, connection.client, connection.scope) == (member, client, "read")
        assert abs(
            (connection.expires_at - connection.created_at) - timedelta(days=90)
        ) < timedelta(seconds=5)
        entry = AuditEntry.objects.get(action="oauth.connected")
        assert entry.actor == member
        assert entry.entity_type == "oauthconnection" and entry.entity_id == connection.pk
        assert "Claude" in entry.summary and "read only" in entry.summary
        assert entry.via == ""  # the person did it, in the browser

    def test_no_secret_is_stored(self, member):
        grant, _, _ = connect(member)
        stored = AccessToken.objects.get()
        connection = OAuthConnection.objects.get()
        assert stored.token_hash == tokens.hash_token(grant.access_token)
        assert connection.refresh_hash == tokens.hash_token(grant.refresh_token)
        everything = (
            repr(vars(stored)) + repr(vars(connection)) + repr(AuditEntry.objects.all().values())
        )
        assert grant.access_token not in everything and grant.refresh_token not in everything
        assert "access_token" not in repr(grant) and "lt_pat_" not in repr(grant)

    def test_its_audit_label_is_the_clients_name_and_a_stable_connection_code(self, member):
        grant, _, client = connect(member)
        connection = OAuthConnection.objects.get()
        token, _user = services.authenticate_bearer(grant.access_token)
        assert token.prefix == connection.prefix
        assert len(connection.prefix) == 8
        # the label a call carries does not change when the token is renewed
        renewed = oauth.refresh(client_id=client.client_id, refresh_token=grant.refresh_token)
        again, _user = services.authenticate_bearer(renewed.access_token)
        assert again.prefix == token.prefix and again.pk != token.pk

    def test_a_wrong_verifier_burns_the_code(self, member):
        client = register()
        verifier, challenge = pkce()
        asked = request_for(client, challenge)
        code = query_of(oauth.approve(member, asked, "read"))["code"]

        def trade(secret_verifier):
            return oauth.exchange_code(
                client_id=client.client_id,
                code=code,
                redirect_uri=asked.redirect_uri,
                code_verifier=secret_verifier,
            )

        with pytest.raises(oauth.OAuthError) as raised:
            trade(pkce()[0])
        assert raised.value.error == "invalid_grant"
        with pytest.raises(oauth.OAuthError):  # even the right one is too late now
            trade(verifier)
        assert not OAuthConnection.objects.exists()

    @pytest.mark.parametrize("verifier", ["", "short", "x" * 129, "not valid!" * 6])
    def test_a_verifier_that_is_not_one_is_refused(self, member, verifier):
        client = register()
        _, challenge = pkce()
        asked = request_for(client, challenge)
        code = query_of(oauth.approve(member, asked, "read"))["code"]
        with pytest.raises(oauth.OAuthError):
            oauth.exchange_code(
                client_id=client.client_id,
                code=code,
                redirect_uri=asked.redirect_uri,
                code_verifier=verifier,
            )

    def test_the_address_must_be_the_one_in_the_request(self, member):
        client = register(uris=[CALLBACK, "https://claude.ai/other"])
        verifier, challenge = pkce()
        asked = request_for(client, challenge)
        code = query_of(oauth.approve(member, asked, "read"))["code"]
        with pytest.raises(oauth.OAuthError) as raised:
            oauth.exchange_code(
                client_id=client.client_id,
                code=code,
                redirect_uri="https://claude.ai/other",
                code_verifier=verifier,
            )
        assert "redirect_uri" in raised.value.description

    def test_the_code_expires_after_two_minutes(self, member):
        client = register()
        verifier, challenge = pkce()
        asked = request_for(client, challenge)
        with freeze_time("2026-12-14 10:00:00") as clock:
            code = query_of(oauth.approve(member, asked, "read"))["code"]
            clock.tick(timedelta(minutes=2, seconds=1))
            with pytest.raises(oauth.OAuthError) as raised:
                oauth.exchange_code(
                    client_id=client.client_id,
                    code=code,
                    redirect_uri=asked.redirect_uri,
                    code_verifier=verifier,
                )
        assert "expired" in raised.value.description

    def test_a_code_belongs_to_the_client_it_was_made_for(self, member):
        client, other = register(), register("Other")
        verifier, challenge = pkce()
        asked = request_for(client, challenge)
        code = query_of(oauth.approve(member, asked, "read"))["code"]
        with pytest.raises(oauth.OAuthError):
            oauth.exchange_code(
                client_id=other.client_id,
                code=code,
                redirect_uri=asked.redirect_uri,
                code_verifier=verifier,
            )

    def test_an_unknown_client_and_a_code_that_is_not_one_are_refused(self):
        with pytest.raises(oauth.OAuthError) as raised:
            oauth.exchange_code(client_id="nope", code="x", redirect_uri="", code_verifier="")
        assert raised.value.error == "invalid_client"
        client = register()
        for code in ("", "garbage", tokens.CODE_PREFIX + "x" * 43):
            with pytest.raises(oauth.OAuthError) as raised:
                oauth.exchange_code(
                    client_id=client.client_id,
                    code=code,
                    redirect_uri=CALLBACK,
                    code_verifier="v" * 50,
                )
            assert raised.value.error == "invalid_grant"

    def test_using_a_code_twice_revokes_what_the_first_use_made(self, member):
        client = register()
        verifier, challenge = pkce()
        asked = request_for(client, challenge)
        code = query_of(oauth.approve(member, asked, "read"))["code"]
        arguments = {
            "client_id": client.client_id,
            "code": code,
            "redirect_uri": asked.redirect_uri,
            "code_verifier": verifier,
        }
        first = oauth.exchange_code(**arguments)
        assert services.authenticate_bearer(first.access_token) is not None
        with pytest.raises(oauth.OAuthError) as raised:
            oauth.exchange_code(**arguments)
        assert "already been used" in raised.value.description
        # somebody else has a copy of the code, so what it made is switched off
        assert services.authenticate_bearer(first.access_token) is None
        assert OAuthConnection.objects.get().revoked_at is not None
        with pytest.raises(oauth.OAuthError):
            oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)

    def test_a_deactivated_person_gets_nothing(self, member):
        client = register()
        verifier, challenge = pkce()
        asked = request_for(client, challenge)
        code = query_of(oauth.approve(member, asked, "read"))["code"]
        member.is_active = False
        member.save()
        with pytest.raises(oauth.OAuthError):
            oauth.exchange_code(
                client_id=client.client_id,
                code=code,
                redirect_uri=asked.redirect_uri,
                code_verifier=verifier,
            )
        assert not OAuthConnection.objects.exists()

    def test_signing_the_same_assistant_in_again_replaces_its_connection(self, member):
        client = register()
        first, _, _ = connect(member, client, "read_write")
        second, _, _ = connect(member, client, "read")
        assert services.authenticate_bearer(first.access_token) is None
        assert services.authenticate_bearer(second.access_token) is not None
        assert OAuthConnection.objects.filter(revoked_at__isnull=True).count() == 1
        assert OAuthConnection.objects.get(revoked_at__isnull=True).scope == "read"
        assert AuditEntry.objects.filter(action="oauth.disconnected").count() == 1

    def test_two_people_may_connect_the_same_assistant(self, member, staff):
        client = register()
        a, _, _ = connect(member, client)
        b, _, _ = connect(staff, client)
        assert services.authenticate_bearer(a.access_token)[1] == member
        assert services.authenticate_bearer(b.access_token)[1] == staff


# --- What the token may do ----------------------------------------------------------------------
class TestWhatTheTokenMayDo:
    def test_read_only_holds_only_the_read_codes_and_read_and_act_the_whole_role(self, staff):
        read, _, _ = connect(staff, register("A"), "read")
        act, _, _ = connect(staff, register("B"), "read_write")
        read_token = services.authenticate_bearer(read.access_token)[0]
        act_token = services.authenticate_bearer(act.access_token)[0]
        assert read_token.effective_permissions < act_token.effective_permissions
        assert act_token.effective_permissions == staff.permission_codes
        assert not read_token.has_permission("loans.manage")
        assert act_token.has_permission("loans.manage")

    def test_it_follows_the_owners_role_as_it_is_now(self, staff):
        grant, _, _ = connect(staff, scope="read_write")
        viewer = Role.objects.get(name="Viewer")
        staff.role = viewer
        staff.save()
        token = services.authenticate_bearer(grant.access_token)[0]
        assert not token.has_permission("loans.manage")

    def test_it_stops_when_the_owner_is_deactivated(self, member):
        grant, _, client = connect(member)
        member.is_active = False
        member.save()
        assert services.authenticate_bearer(grant.access_token) is None
        with pytest.raises(oauth.OAuthError):
            oauth.refresh(client_id=client.client_id, refresh_token=grant.refresh_token)

    def test_it_is_not_one_of_the_keys_a_person_makes(self, member):
        connect(member)
        assert AccessToken.objects.filter(user=member, connection__isnull=False).count() == 1
        for number in range(services.MAX_ACTIVE_TOKENS):  # the limit of ten keys is untouched
            services.create_token(member, name=f"Key {number}")


# --- Renewing -----------------------------------------------------------------------------------
class TestRefreshing:
    def test_gives_new_tokens_and_the_old_refresh_token_stops_working(self, member):
        first, _, client = connect(member)
        second = oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)
        assert second.access_token != first.access_token
        assert second.refresh_token != first.refresh_token
        assert second.scope == first.scope and second.expires_in == 3600
        assert services.authenticate_bearer(second.access_token) is not None
        third = oauth.refresh(client_id=client.client_id, refresh_token=second.refresh_token)
        assert services.authenticate_bearer(third.access_token) is not None

    def test_the_old_access_token_runs_out_by_itself_rather_than_at_once(self, member):
        first, _, client = connect(member)
        oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)
        assert services.authenticate_bearer(first.access_token) is not None
        with freeze_time(timezone.now() + timedelta(hours=1, minutes=1)):
            assert services.authenticate_bearer(first.access_token) is None

    def test_an_old_refresh_token_used_again_means_a_copy_so_everything_is_revoked(self, member):
        first, _, client = connect(member)
        second = oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)
        after_the_grace = timezone.now() + oauth.REFRESH_RETRY_GRACE + timedelta(seconds=1)
        with freeze_time(after_the_grace), pytest.raises(oauth.OAuthError) as raised:
            oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)
        assert raised.value.error == "invalid_grant"
        # the thief's attempt ends the real assistant's connection too: it must be signed in again
        assert services.authenticate_bearer(second.access_token) is None
        with pytest.raises(oauth.OAuthError):
            oauth.refresh(client_id=client.client_id, refresh_token=second.refresh_token)
        entry = AuditEntry.objects.get(action="oauth.disconnected")
        assert "used twice" in entry.summary and entry.actor == member

    def test_it_belongs_to_the_client_it_was_issued_to(self, member):
        first, _, _ = connect(member)
        other = register("Other")
        with pytest.raises(oauth.OAuthError):
            oauth.refresh(client_id=other.client_id, refresh_token=first.refresh_token)
        assert OAuthConnection.objects.get().revoked_at is None  # a stranger's try ends nothing

    @pytest.mark.parametrize(
        "raw", ["", "garbage", tokens.REFRESH_PREFIX + "x" * 43, "lt_pat_" + "x" * 43]
    )
    def test_a_refresh_token_that_is_not_one_is_refused(self, raw):
        client = register()
        with pytest.raises(oauth.OAuthError) as raised:
            oauth.refresh(client_id=client.client_id, refresh_token=raw)
        assert raised.value.error == "invalid_grant"

    def test_the_connection_ends_after_ninety_days_and_its_tokens_never_outlive_it(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            clock.tick(timedelta(days=89, hours=23, minutes=30))
            last = oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)
            assert last.expires_in == 30 * 60  # cut short at the end of the connection
            clock.tick(timedelta(minutes=31))
            assert services.authenticate_bearer(last.access_token) is None
            with pytest.raises(oauth.OAuthError) as raised:
                oauth.refresh(client_id=client.client_id, refresh_token=last.refresh_token)
            assert "ended" in raised.value.description

    def test_housekeeping_drops_tokens_that_ran_out_long_ago(self, member):
        first, _, client = connect(member)
        with freeze_time(timezone.now() + timedelta(days=3)):
            second = oauth.refresh(client_id=client.client_id, refresh_token=first.refresh_token)
        assert AccessToken.objects.count() == 1
        assert AccessToken.objects.get().token_hash == tokens.hash_token(second.access_token)


# --- A retry is not a copy ----------------------------------------------------------------------
def refresh_with(client, grant):
    return oauth.refresh(client_id=client.client_id, refresh_token=grant.refresh_token)


def refused(client, grant):
    """The error the token endpoint would answer for this refresh token."""
    with pytest.raises(oauth.OAuthError) as raised:
        refresh_with(client, grant)
    return raised.value


def connection_is_alive():
    return OAuthConnection.objects.get().revoked_at is None


class TestARetriedRefresh:
    """A client that never received the answer to its refresh asks again with the token it still
    holds. Within `REFRESH_RETRY_GRACE` of the rotation that replaced it, that is answered with
    working tokens; later it is a copy, and ends the connection."""

    def test_a_retry_within_the_grace_period_gets_working_tokens_and_the_connection_lives(
        self, member
    ):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            lost = refresh_with(client, first)  # the answer the client never received
            clock.tick(timedelta(seconds=20))
            retry = refresh_with(client, first)  # it asks again with the token it still holds
            assert connection_is_alive()
            assert retry.refresh_token not in (first.refresh_token, lost.refresh_token)
            assert retry.access_token not in (first.access_token, lost.access_token)
            assert services.authenticate_bearer(retry.access_token) is not None
            carried_on = refresh_with(client, retry)
            assert services.authenticate_bearer(carried_on.access_token) is not None
        assert not AuditEntry.objects.filter(action="oauth.disconnected").exists()

    def test_the_boundary_is_the_grace_period_and_not_a_second_more(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            refresh_with(client, first)
            clock.tick(oauth.REFRESH_RETRY_GRACE)
            refresh_with(client, first)  # exactly at the end: still a retry
            clock.tick(timedelta(seconds=1))
            assert refused(client, first).error == "invalid_grant"
        assert not connection_is_alive()

    def test_the_grace_period_is_between_half_a_minute_and_a_minute(self):
        assert timedelta(seconds=30) <= oauth.REFRESH_RETRY_GRACE <= timedelta(seconds=60)

    def test_a_client_that_did_receive_the_first_answer_keeps_working(self, member):
        """Two workers refresh at the same moment: one holds the answer to the first request, the
        other the answer to the retry. Whichever the client keeps must work, at any later time."""
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            received = refresh_with(client, first)
            clock.tick(timedelta(seconds=2))
            refresh_with(client, first)  # the other worker's answer
            clock.tick(timedelta(hours=3))  # long after the grace period
            assert services.authenticate_bearer(received.access_token) is None  # it ran out
            carried_on = refresh_with(client, received)  # but its refresh token works
            assert services.authenticate_bearer(carried_on.access_token) is not None
        assert connection_is_alive()

    def test_the_answer_to_the_retry_works_too(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            refresh_with(client, first)
            clock.tick(timedelta(seconds=2))
            replayed = refresh_with(client, first)
            clock.tick(timedelta(hours=3))
            carried_on = refresh_with(client, replayed)
            assert services.authenticate_bearer(carried_on.access_token) is not None
        assert connection_is_alive()

    def test_using_either_of_the_two_retires_the_other_without_ending_the_connection(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            received = refresh_with(client, first)
            replayed = refresh_with(client, first)
            clock.tick(timedelta(minutes=5))
            refresh_with(client, replayed)
            error = refused(client, received)  # nothing issued, nothing revoked
        assert error.error == "invalid_grant"
        assert connection_is_alive()

    def test_the_access_tokens_of_both_answers_work_until_they_run_out(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            received = refresh_with(client, first)
            replayed = refresh_with(client, first)
            for grant in (first, received, replayed):
                assert services.authenticate_bearer(grant.access_token) is not None
            clock.tick(timedelta(hours=1, seconds=1))
            for grant in (first, received, replayed):
                assert services.authenticate_bearer(grant.access_token) is None

    def test_retrying_does_not_renew_the_grace_period(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            refresh_with(client, first)
            clock.tick(timedelta(seconds=50))
            refresh_with(client, first)  # a retry, within the minute
            clock.tick(timedelta(seconds=20))  # 70 seconds after the rotation that replaced it
            assert refused(client, first).error == "invalid_grant"
        assert not connection_is_alive()

    def test_after_the_grace_period_the_old_token_ends_the_connection_even_after_a_retry(
        self, member
    ):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            refresh_with(client, first)
            clock.tick(timedelta(seconds=5))
            retry = refresh_with(client, first)
            clock.tick(timedelta(seconds=90))
            refused(client, first)
            # everything the connection handed out is now dead, the answer to the retry included
            assert services.authenticate_bearer(retry.access_token) is None
            assert refused(client, retry).error == "invalid_grant"
        entry = AuditEntry.objects.get(action="oauth.disconnected")
        assert "used twice" in entry.summary and entry.actor == member

    def test_a_third_retry_replaces_the_oldest_unclaimed_token(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            lost = refresh_with(client, first)
            clock.tick(timedelta(seconds=1))
            second_try = refresh_with(client, first)
            clock.tick(timedelta(seconds=1))
            refresh_with(client, first)
            # at most two are good: the answers to the second retry and to the third
            assert refused(client, lost).error == "invalid_grant"
            refresh_with(client, second_try)
        assert connection_is_alive()

    def test_without_a_recorded_rotation_there_is_no_grace(self, member):
        """A connection last rotated by a release that did not write the time behaves as before."""
        first, _, client = connect(member)
        refresh_with(client, first)
        OAuthConnection.objects.update(refresh_rotated_at=None)
        assert refused(client, first).error == "invalid_grant"
        assert not connection_is_alive()

    def test_a_retry_cannot_be_made_by_another_client(self, member):
        first, _, client = connect(member)
        refresh_with(client, first)
        other = register("Other")
        assert refused(other, first).error == "invalid_grant"
        assert connection_is_alive()

    def test_a_retry_after_the_connection_has_ended_is_refused_and_says_why(self, member):
        with freeze_time("2026-12-14 10:00:00") as clock:
            first, _, client = connect(member)
            clock.tick(timedelta(days=89, hours=23, minutes=59, seconds=30))
            last = refresh_with(client, first)
            clock.tick(timedelta(seconds=40))  # within a minute of the rotation, past the 90 days
            assert "ended" in refused(client, first).description
            assert "ended" in refused(client, last).description

    def test_a_retry_for_a_deactivated_person_is_refused(self, member):
        first, _, client = connect(member)
        refresh_with(client, first)
        member.is_active = False
        member.save()
        assert "ended" in refused(client, first).description

    def test_the_assistant_can_end_the_connection_with_either_token(self, member):
        first, _, client = connect(member)
        received = refresh_with(client, first)
        refresh_with(client, first)
        connection = OAuthConnection.objects.get()
        assert connection.alternate_refresh_hash == tokens.hash_token(received.refresh_token)
        oauth.revoke_by_token(received.refresh_token, client.client_id)
        connection.refresh_from_db()
        assert connection.revoked_at is not None and connection.alternate_refresh_hash is None

    def test_only_hashes_are_kept(self, member):
        first, _, client = connect(member)
        lost = refresh_with(client, first)
        retry = refresh_with(client, first)
        row = OAuthConnection.objects.get()
        stored = {row.refresh_hash, row.previous_refresh_hash, row.alternate_refresh_hash}
        raw = {first.refresh_token, lost.refresh_token, retry.refresh_token}
        assert stored == {tokens.hash_token(secret) for secret in raw}
        assert not raw & stored


# --- Ending it ----------------------------------------------------------------------------------
class TestEndingAConnection:
    def test_the_person_can_disconnect_and_everything_stops(self, member):
        grant, _, client = connect(member)
        connection = OAuthConnection.objects.get()
        oauth.disconnect(connection, member)
        assert services.authenticate_bearer(grant.access_token) is None
        with pytest.raises(oauth.OAuthError):
            oauth.refresh(client_id=client.client_id, refresh_token=grant.refresh_token)
        entry = AuditEntry.objects.get(action="oauth.disconnected")
        assert entry.actor == member and "Disconnected" in entry.summary
        assert grant.access_token not in entry.summary

    def test_doing_it_twice_changes_nothing_more(self, member):
        connect(member)
        connection = OAuthConnection.objects.get()
        oauth.disconnect(connection, member)
        stamp = OAuthConnection.objects.get().revoked_at
        oauth.disconnect(connection, member)
        assert OAuthConnection.objects.get().revoked_at == stamp
        assert AuditEntry.objects.filter(action="oauth.disconnected").count() == 1

    def test_only_the_owner_may(self, member, staff):
        connect(member)
        with pytest.raises(DomainError) as raised:
            oauth.disconnect(OAuthConnection.objects.get(), staff)
        assert raised.value.status_code == 403
        assert OAuthConnection.objects.get().revoked_at is None

    def test_the_assistant_can_say_it_is_done_with_either_token(self, member):
        for use in ("access_token", "refresh_token"):
            grant, _, client = connect(member, register(f"via {use}"))
            oauth.revoke_by_token(getattr(grant, use), client.client_id)
            assert services.authenticate_bearer(grant.access_token) is None
            with pytest.raises(oauth.OAuthError):
                oauth.refresh(client_id=client.client_id, refresh_token=grant.refresh_token)

    def test_but_not_for_somebody_elses_token_and_it_never_says_whether_it_knew_it(self, member):
        grant, _, client = connect(member)
        other = register("Other")
        assert oauth.revoke_by_token(grant.access_token, other.client_id) is None
        assert oauth.revoke_by_token("garbage", client.client_id) is None
        assert oauth.revoke_by_token(None, None) is None
        assert services.authenticate_bearer(grant.access_token) is not None

    def test_a_personal_key_is_not_one_the_assistant_can_revoke_this_way(self, member):
        issued = services.create_token(member, name="Laptop")
        client = register()
        oauth.revoke_by_token(issued.secret, client.client_id)
        assert services.authenticate_bearer(issued.secret) is not None

    def test_the_list_holds_only_working_connections_with_when_they_were_last_used(self, member):
        grant, _, _ = connect(member, register("Kept"))
        gone, _, _ = connect(member, register("Gone"))
        oauth.disconnect(OAuthConnection.objects.get(client__name="Gone"), member)
        with freeze_time(timezone.now() + timedelta(hours=1)):
            pass
        listed = list(oauth.listed_connections(member))
        assert [row.client.name for row in listed] == ["Kept"]
        assert listed[0].last_used_at is None
        services.authenticate_bearer(grant.access_token)  # a use is noted when its request commits
        AccessToken.objects.filter(connection=listed[0]).update(last_used_at=timezone.now())
        assert next(iter(oauth.listed_connections(member))).last_used_at is not None
        assert gone  # silence the unused name: it is the point of the second connection
