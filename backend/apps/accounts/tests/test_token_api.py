"""The access-key API under /api/v1/me/tokens/, and the rule that a key is useless on the REST API.

Service-level behaviour (hashing, expiry, the cap, permissions) is in `test_tokens.py`.
"""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from freezegun import freeze_time
from rest_framework.schemas.generators import EndpointEnumerator
from rest_framework.test import APIClient

from apps.accounts import services
from apps.accounts.models import AccessToken
from apps.audit.models import AuditEntry

URL = "/api/v1/me/tokens/"
SECRET_SHAPE = re.compile(r"lt_pat_[A-Za-z0-9_-]{43}")


def bearer(secret: str) -> dict:
    return {"HTTP_AUTHORIZATION": f"Bearer {secret}"}


def create(client, **body):
    body.setdefault("name", "Laptop assistant")
    return client.post(URL, body)


# --- Creating ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_creating_a_key_returns_it_once_and_stores_only_a_hash(member, api_client):
    response = create(api_client(member), scope="read_write", expires_in_days=30)
    assert response.status_code == 201, response.json()
    body = response.json()

    assert SECRET_SHAPE.fullmatch(body["token"])
    assert (body["name"], body["scope"], body["status"]) == (
        "Laptop assistant",
        "read_write",
        "active",
    )
    assert body["prefix"] == body["token"][7:15]
    assert body["last_used_at"] is None and body["revoked_at"] is None
    assert "token_hash" not in body

    row = AccessToken.objects.get(pk=body["id"])
    assert row.user == member
    assert row.token_hash != body["token"] and len(row.token_hash) == 64
    stored = " ".join(str(v) for v in AccessToken.objects.filter(pk=row.pk).values().get().values())
    assert body["token"] not in stored


@pytest.mark.django_db
def test_the_response_that_holds_the_secret_is_never_cached(member, api_client):
    response = create(api_client(member))
    control = response["Cache-Control"]
    assert "no-store" in control and "no-cache" in control and "private" in control


@pytest.mark.django_db
def test_a_key_is_read_only_and_lasts_90_days_unless_told_otherwise(member, api_client):
    with freeze_time("2026-12-12 10:00:00"):
        body = create(api_client(member)).json()
    assert body["scope"] == "read"
    assert AccessToken.objects.get(pk=body["id"]).expires_at == datetime(
        2027, 3, 12, 10, 0, tzinfo=UTC
    )


@pytest.mark.django_db
@pytest.mark.parametrize("days", [30, 90, 365, "90"])
def test_the_offered_lifetimes_are_accepted(member, api_client, days):
    assert create(api_client(member), expires_in_days=days).status_code == 201


@pytest.mark.django_db
@pytest.mark.parametrize("days", [0, 1, 45, 366, 3650, -90, None, "never", "", 90.5, [90], True])
def test_other_lifetimes_and_a_key_that_never_expires_are_refused(member, api_client, days):
    response = create(api_client(member), expires_in_days=days)
    assert response.status_code == 400
    assert "expires_in_days" in response.json()
    assert not AccessToken.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["admin", "write", "READ", "", None, 1, ["read"]])
def test_unknown_scopes_are_refused(member, api_client, scope):
    response = create(api_client(member), scope=scope)
    assert response.status_code == 400
    assert "scope" in response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("name", [None, "", "   ", "x" * 61, "lt_pat_" + "a" * 43, "key lt_pat_x"])
def test_bad_names_are_refused_with_the_error_on_the_name_field(member, api_client, name):
    response = create(api_client(member), name=name)
    assert response.status_code == 400
    assert "name" in response.json()
    assert not AccessToken.objects.exists()


@pytest.mark.django_db
def test_the_name_is_required(member, api_client):
    response = api_client(member).post(URL, {})
    assert response.status_code == 400
    assert "name" in response.json()


@pytest.mark.django_db
def test_an_error_never_echoes_a_pasted_key_back(member, api_client):
    pasted = "lt_pat_" + "Z" * 43
    response = create(api_client(member), name=pasted)
    assert response.status_code == 400
    assert pasted not in response.content.decode()


@pytest.mark.django_db
def test_the_eleventh_active_key_is_a_409_with_a_plain_message(member, api_client):
    client = api_client(member)
    for number in range(10):
        assert create(client, name=f"Key {number}").status_code == 201
    response = create(client, name="One too many")
    assert response.status_code == 409
    assert response.json()["code"] == "token_limit"
    assert "10" in response.json()["detail"]
    assert member.access_tokens.count() == 10  # and the failed request left nothing behind


@pytest.mark.django_db
def test_revoking_makes_room_under_the_limit(member, api_client):
    client = api_client(member)
    ids = [create(client, name=f"Key {n}").json()["id"] for n in range(10)]
    assert client.delete(f"{URL}{ids[0]}/").status_code == 204
    assert create(client, name="Replacement").status_code == 201


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role", ["Admin", "OSC Manager", "OSC Staff", "Committee Member", "Viewer"]
)
def test_any_signed_in_person_can_manage_their_own_keys(make_user, api_client, role):
    client = api_client(make_user(f"{role.replace(' ', '')}@example.com", role=role))
    body = create(client).json()
    assert client.get(URL).status_code == 200
    assert client.delete(f"{URL}{body['id']}/").status_code == 204


# --- Listing ------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_the_list_never_contains_a_secret_or_a_hash(member, api_client):
    client = api_client(member)
    secrets = [create(client, name=f"Key {n}").json()["token"] for n in range(3)]
    response = client.get(URL)
    assert response.status_code == 200

    text = response.content.decode()
    hashes = list(AccessToken.objects.values_list("token_hash", flat=True))
    assert not any(secret in text or secret[7:] in text for secret in secrets)
    assert not any(value in text for value in hashes)
    assert "token_hash" not in text and "token" not in {k for row in response.json() for k in row}
    assert not SECRET_SHAPE.search(text)


@pytest.mark.django_db
def test_the_list_is_the_signed_in_persons_own_keys_newest_first(member, make_user, api_client):
    other = make_user("other@example.com")
    with freeze_time("2026-12-01"):
        first = create(api_client(member), name="First").json()
    with freeze_time("2026-12-02"):
        second = create(api_client(member), name="Second").json()
    create(api_client(other), name="Not mine")

    rows = api_client(member).get(URL).json()
    assert isinstance(rows, list)  # a plain array, not a paginated object
    assert [row["name"] for row in rows] == ["Second", "First"]
    assert [row["id"] for row in rows] == [second["id"], first["id"]]


@pytest.mark.django_db
def test_the_list_says_whether_each_key_is_active_expired_or_revoked(member, api_client):
    client = api_client(member)
    with freeze_time("2026-12-01"):
        short = create(client, name="Short", expires_in_days=30).json()
        revoked = create(client, name="Revoked", expires_in_days=365).json()
        current = create(client, name="Current", expires_in_days=365).json()
    client.delete(f"{URL}{revoked['id']}/")

    with freeze_time("2027-02-01"):
        rows = {row["name"]: row for row in client.get(URL).json()}
    assert rows["Short"]["status"] == "expired" and rows["Short"]["id"] == short["id"]
    assert rows["Revoked"]["status"] == "revoked"
    assert rows["Revoked"]["revoked_at"] is not None
    assert rows["Current"]["status"] == "active" and rows["Current"]["id"] == current["id"]


@pytest.mark.django_db
def test_the_list_shows_when_a_key_was_last_used(
    member, api_client, django_capture_on_commit_callbacks
):
    client = api_client(member)
    body = create(client).json()
    assert client.get(URL).json()[0]["last_used_at"] is None
    with django_capture_on_commit_callbacks(execute=True):  # the write is made at commit
        assert services.authenticate_bearer(body["token"]) is not None
    assert client.get(URL).json()[0]["last_used_at"] is not None


# --- Revoking -----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_revoking_a_key_stops_it_working_and_keeps_the_row(member, api_client):
    client = api_client(member)
    body = create(client).json()
    assert services.authenticate_bearer(body["token"]) is not None

    assert client.delete(f"{URL}{body['id']}/").status_code == 204
    assert services.authenticate_bearer(body["token"]) is None
    row = AccessToken.objects.get(pk=body["id"])
    assert row.revoked_at is not None
    assert client.get(URL).json()[0]["status"] == "revoked"


@pytest.mark.django_db
def test_revoking_twice_is_fine_and_is_audited_once(member, api_client):
    client = api_client(member)
    body = create(client).json()
    assert client.delete(f"{URL}{body['id']}/").status_code == 204
    assert client.delete(f"{URL}{body['id']}/").status_code == 204
    assert AuditEntry.objects.filter(action="token.revoked").count() == 1


@pytest.mark.django_db
def test_nobody_can_see_or_revoke_someone_elses_key(member, make_user, api_client):
    other = make_user("other@example.com")
    theirs = create(api_client(other), name="Theirs").json()

    assert api_client(member).get(URL).json() == []
    assert api_client(member).delete(f"{URL}{theirs['id']}/").status_code == 404
    assert AccessToken.objects.get(pk=theirs["id"]).revoked_at is None
    assert services.authenticate_bearer(theirs["token"]) is not None


@pytest.mark.django_db
def test_revoking_an_unknown_key_is_a_404(member, api_client):
    assert api_client(member).delete(f"{URL}99999/").status_code == 404


@pytest.mark.django_db
def test_there_is_no_way_to_read_or_change_one_key(member, api_client):
    client = api_client(member)
    body = create(client).json()
    detail = f"{URL}{body['id']}/"
    # Not offered at all: denied by the permission map (403) or refused as a method (405).
    assert client.get(detail).status_code in (403, 405)
    assert client.patch(detail, {"scope": "read_write"}).status_code in (403, 405)
    assert client.put(detail, {"name": "x"}).status_code in (403, 405)
    assert AccessToken.objects.get(pk=body["id"]).scope == "read"


# --- Audit --------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_creating_and_revoking_are_audited_without_the_secret(member, api_client):
    client = api_client(member)
    body = create(client, name="Laptop assistant", scope="read_write").json()
    client.delete(f"{URL}{body['id']}/")

    created = AuditEntry.objects.get(action="token.created")
    revoked = AuditEntry.objects.get(action="token.revoked")
    for entry in (created, revoked):
        assert entry.actor == member
        assert (entry.entity_type, entry.entity_id) == ("accesstoken", body["id"])
        assert "Laptop assistant" in entry.summary and "read and act" in entry.summary
        dump = json.dumps([entry.summary, entry.actor_label, entry.changes])
        assert body["token"] not in dump and body["token"][7:] not in dump
        assert AccessToken.objects.get(pk=body["id"]).token_hash not in dump


@pytest.mark.django_db
def test_a_refused_creation_writes_no_audit_entry(member, api_client):
    create(api_client(member), name="")
    assert not AuditEntry.objects.filter(action="token.created").exists()


@pytest.mark.django_db
def test_the_audit_api_shows_the_entries_to_those_who_may_read_it(member, make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    body = create(api_client(member)).json()
    rows = api_client(manager).get("/api/v1/audit/?action=token.").json()["results"]
    assert [row["action"] for row in rows] == ["token.created"]
    assert body["token"] not in json.dumps(rows)


# --- Only a person signed in with a session can manage keys ---------------------------------------
@pytest.mark.django_db
def test_signed_out_requests_are_401(api_client):
    client = api_client()
    assert client.get(URL).status_code == 401
    assert client.post(URL, {"name": "x"}).status_code == 401
    assert client.delete(f"{URL}1/").status_code == 401
    assert not AccessToken.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_a_key_can_never_create_list_or_revoke_keys(make_user, scope):
    admin = make_user("admin@example.com", role="Admin")
    issued = services.create_token(admin, name="The key", scope=scope)
    other = services.create_token(admin, name="Another")
    client = APIClient()
    headers = bearer(issued.secret)

    assert client.get(URL, **headers).status_code == 401
    assert client.post(URL, {"name": "Minted by a key"}, **headers).status_code == 401
    assert client.delete(f"{URL}{other.token.pk}/", **headers).status_code == 401
    assert AccessToken.objects.count() == 2
    assert AccessToken.objects.get(pk=other.token.pk).revoked_at is None


@pytest.mark.django_db
def test_a_real_session_works_and_enforces_the_csrf_token(member):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(member)
    client.get("/api/auth/me")  # primes the csrftoken cookie, as the SPA does on load
    csrf = client.cookies["csrftoken"].value

    assert client.post(URL, {"name": "No token"}, format="json").status_code == 403
    assert not AccessToken.objects.exists()
    response = client.post(URL, {"name": "With token"}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert response.status_code == 201
    body = response.json()
    assert client.delete(f"{URL}{body['id']}/").status_code == 403
    assert client.delete(f"{URL}{body['id']}/", HTTP_X_CSRFTOKEN=csrf).status_code == 204


@pytest.mark.django_db
def test_a_deactivated_person_cannot_manage_keys(member):
    client = APIClient()
    client.force_login(member)
    member.is_active = False
    member.save()
    assert client.get(URL).status_code in (401, 403)
    assert client.post(URL, {"name": "x"}).status_code in (401, 403)


# --- A key is useless on every REST and sign-in endpoint ----------------------------------------
PUBLIC = {
    "/api/auth/config",
    "/api/auth/dev/users",
    "/api/auth/dev/login",
}


def rest_endpoints() -> list[tuple[str, str]]:
    """Every (path, method) the DRF views under /api/v1 and /api/auth expose, with `{id}` etc.
    filled in. Walking the URL configuration means a new endpoint is covered without anyone
    remembering to add it here."""
    found = []
    for path, method, _view in EndpointEnumerator().get_api_endpoints():
        if path.startswith(("/api/v1/", "/api/auth/")):
            found.append((re.sub(r"\{[^}]+\}", "1", path), method))
    return sorted(set(found))


@pytest.mark.django_db
def test_the_walk_really_covers_the_api():
    endpoints = rest_endpoints()
    paths = {path for path, _ in endpoints}
    assert len(endpoints) > 60
    assert {"/api/v1/loans/", "/api/v1/users/", "/api/v1/me/tokens/", "/api/auth/me"} <= paths
    assert ("/api/v1/loans/", "POST") in endpoints
    assert ("/api/v1/me/tokens/1/", "DELETE") in endpoints


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_a_key_gets_nothing_from_any_rest_or_auth_endpoint(make_user, scope):
    """Even an administrator's key: with no session, every endpoint answers as it does to a
    stranger (401, or the same public answer), so a key cannot be used outside the MCP endpoint."""
    admin = make_user("admin@example.com", role="Admin")
    secret = services.create_token(admin, name="Strong", scope=scope).secret
    before = AccessToken.objects.get().last_used_at

    open_to_strangers = set()
    for path, method in rest_endpoints():
        client = APIClient()
        stranger = client.generic(method, path, "{}", content_type="application/json")
        with_key = client.generic(
            method, path, "{}", content_type="application/json", **bearer(secret)
        )
        assert with_key.status_code == stranger.status_code, (method, path)
        if stranger.status_code != 401:
            open_to_strangers.add(path)
        else:
            assert with_key.status_code == 401, (method, path, with_key.status_code)

    # The endpoints that answer without sign-in are exactly the ones named here, so a new public
    # endpoint is a conscious decision (and a key is no better off on it than anybody else).
    assert open_to_strangers == PUBLIC
    assert AccessToken.objects.get().last_used_at == before  # the REST API never even looked at it
    assert AuditEntry.objects.filter(action__startswith="token.").count() == 1  # only the creation


@pytest.mark.django_db
def test_a_key_does_not_improve_a_real_session_either(member, make_user):
    """The Authorization header is not consulted at all: a session user stays themselves."""
    admin = make_user("admin@example.com", role="Admin")
    secret = services.create_token(admin, name="Strong", scope="read_write").secret
    client = APIClient()
    client.force_login(member)
    assert client.get("/api/v1/users/", **bearer(secret)).status_code == 403
    assert client.get("/api/auth/me", **bearer(secret)).json()["email"] == member.email


# --- The OpenAPI schema ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_the_schema_describes_the_key_endpoints_and_holds_no_example_key():
    schema = SchemaGenerator().get_schema(request=None, public=True)
    assert set(schema["paths"]["/api/v1/me/tokens/"]) == {"get", "post"}
    assert set(schema["paths"]["/api/v1/me/tokens/{id}/"]) == {"delete"}
    created = schema["components"]["schemas"]["AccessTokenCreated"]["properties"]
    assert "token" in created and "token_hash" not in created
    assert "token" not in schema["components"]["schemas"]["AccessToken"]["properties"]
    assert not SECRET_SHAPE.search(json.dumps(schema, default=str))
    assert schema["components"]["schemas"]["AuditEntry"]["properties"]["via"]


@pytest.mark.django_db
def test_expired_keys_cannot_be_listed_as_active(member, api_client):
    """Expiry is judged when the list is read, not when the key was made."""
    body = create(api_client(member), expires_in_days=30).json()
    in_a_month = timezone.now() + timedelta(days=30, seconds=1)
    with freeze_time(in_a_month):
        assert api_client(member).get(URL).json()[0]["status"] == "expired"
        assert services.authenticate_bearer(body["token"]) is None
