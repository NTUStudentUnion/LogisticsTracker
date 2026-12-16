"""The endpoint over HTTP: who may call it, what it refuses, and the protocol end to end.

These go through Django's test client to `/api/mcp`, so the URL configuration, the CSRF exemption,
the view's ordering of checks and the response headers are all exercised as a real client meets
them.
"""

import json
import logging
from datetime import timedelta

import pytest
from django.db import OperationalError
from django.test import Client
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts import services
from apps.accounts.tokens import TOKEN_PREFIX
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee
from apps.core.exceptions import DomainError
from apps.mcp import protocol, ratelimit, views
from apps.mcp.models import RateCounter
from apps.mcp.tests.conftest import ENDPOINT, LEGACY, MODERN, legacy, modern, modern_headers

pytestmark = pytest.mark.django_db

WHOAMI = modern("tools/call", {"name": "whoami", "arguments": {}})


@pytest.fixture
def secret(issue_key, member):
    return issue_key(member, "read")[1]


# --- The switch, the method and the URL --------------------------------------------------------
def test_the_endpoint_answers_at_both_spellings_without_redirecting(mcp, secret):
    for path in ("/api/mcp", "/api/mcp/"):
        reply = mcp(secret, WHOAMI, path=path)
        assert reply.status == 200, path
        assert reply.structured["user"]["email"] == "member@example.com"


def test_the_kill_switch_makes_the_endpoint_a_404_for_everyone(mcp, secret, settings):
    settings.MCP_ENABLED = False
    for key in (secret, None, "lt_pat_" + "x" * 43):
        reply = mcp(key, WHOAMI)
        assert reply.status == 404
        assert "WWW-Authenticate" not in reply
    assert Client().get(ENDPOINT).status_code == 404
    assert Client().options(ENDPOINT).status_code == 404

    settings.MCP_ENABLED = True  # and the same key works again: nothing was revoked
    assert mcp(secret, WHOAMI).status == 200


@pytest.mark.parametrize("verb", ["get", "delete", "put", "patch", "options", "head"])
def test_only_post_is_allowed(secret, verb):
    for headers in ({}, {"Authorization": f"Bearer {secret}"}):
        response = getattr(Client(), verb)(ENDPOINT, headers=headers)
        assert response.status_code == 405, verb
        assert response["Allow"] == "POST"
        assert "Mcp-Session-Id" not in response


def test_a_get_is_refused_rather_than_offered_an_event_stream(secret):
    response = Client().get(
        ENDPOINT, headers={"Accept": "text/event-stream", "Authorization": f"Bearer {secret}"}
    )
    assert response.status_code == 405
    assert "text/event-stream" not in response.get("Content-Type", "")


def test_the_url_is_not_in_the_openapi_schema():
    from drf_spectacular.generators import SchemaGenerator

    paths = SchemaGenerator().get_schema(request=None, public=True)["paths"]
    assert not [path for path in paths if "mcp" in path]


# --- Origin ------------------------------------------------------------------------------------
@pytest.fixture
def origins(settings):
    settings.DEBUG = False
    settings.PUBLIC_BASE_URL = "https://logistics.example.org"
    settings.CSRF_TRUSTED_ORIGINS = [
        "https://other.example.org",
        "https://*.wild.example.org",
        "http://alt.example.org:8080",
    ]


@pytest.mark.parametrize(
    "origin",
    [
        "https://logistics.example.org",
        "HTTPS://Logistics.Example.ORG",
        "https://logistics.example.org:443",
        "https://other.example.org",
        "https://a.wild.example.org",
        "https://a.b.wild.example.org",
        "https://wild.example.org",
        "http://alt.example.org:8080",
    ],
)
def test_the_sites_own_and_trusted_origins_are_served(mcp, secret, origins, origin):
    assert mcp(secret, WHOAMI, headers={"Origin": origin}).status == 200


@pytest.mark.parametrize(
    "origin",
    [
        "null",
        "",
        "not a url",
        "https://evil.example.com",
        "http://logistics.example.org",  # another scheme
        "https://logistics.example.org:8443",  # another port
        "https://logistics.example.org.evil.com",
        "https://evil-logistics.example.org",
        "https://evilwild.example.org",  # not a subdomain of the wildcard
        "https://wild.example.org.evil.com",
        "http://alt.example.org",  # the trusted one names port 8080
        "https://logistics.example.org/path",
        "https://logistics.example.org/",
        "https://user@logistics.example.org",
        "ftp://logistics.example.org",
        "http://localhost:5173",  # loopback is only for DEBUG
        "http://127.0.0.1:8000",
    ],
)
def test_any_other_origin_is_refused_with_403(mcp, secret, origins, origin):
    reply = mcp(secret, WHOAMI, headers={"Origin": origin})
    assert reply.status == 403
    assert reply.error["data"] == {"code": "origin_not_allowed"}
    assert reply.body["id"] is None and "result" not in reply.body


def test_a_request_without_an_origin_is_served(mcp, secret, origins):
    """Desktop clients, scripts and SDKs send none; only a browser page does."""
    assert mcp(secret, WHOAMI).status == 200


def test_the_origin_is_checked_before_the_credentials(mcp, origins):
    reply = mcp(None, WHOAMI, headers={"Origin": "https://evil.example.com"})
    assert reply.status == 403  # not 401: a rebinding page learns nothing about the key


def test_the_origin_is_never_matched_against_the_host_header(mcp, secret, origins, settings):
    """DNS rebinding: the attacker's page sends Origin and Host that agree with each other, and
    the rebound name is one Django accepts (an `ALLOWED_HOSTS` of `*`, as a careless deployment
    has), so Django's own host check cannot be what stops it."""
    settings.ALLOWED_HOSTS = ["*"]
    reply = mcp(
        secret, WHOAMI, headers={"Origin": "https://evil.example.com"}, HTTP_HOST="evil.example.com"
    )
    assert reply.status == 403
    assert reply.error["data"] == {"code": "origin_not_allowed"}


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:5173",
        "http://localhost",
        "https://localhost:8443",
        "http://127.0.0.1:8000",
        "http://[::1]:5173",
    ],
)
def test_loopback_is_allowed_only_while_debug_is_on(mcp, secret, origins, settings, origin):
    settings.DEBUG = True
    assert mcp(secret, WHOAMI, headers={"Origin": origin}).status == 200
    settings.DEBUG = False
    assert mcp(secret, WHOAMI, headers={"Origin": origin}).status == 403


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost.evil.com",
        "http://evil.com",
        "http://127.0.0.1.evil.com",
        "http://0.0.0.0:8000",
    ],
)
def test_debug_does_not_open_anything_but_loopback(mcp, secret, origins, settings, origin):
    settings.DEBUG = True
    assert mcp(secret, WHOAMI, headers={"Origin": origin}).status == 403


# --- Credentials -------------------------------------------------------------------------------
# Every challenge says where the assistant can learn how to sign in (RFC 9728), which is what lets a
# connector start the OAuth sign-in by itself. A client that holds a key never looks at it.
CHALLENGE = (
    'Bearer realm="logistics-tracker", '
    'resource_metadata="http://localhost:5173/.well-known/oauth-protected-resource/api/mcp"'
)


def test_no_credentials_is_401_with_a_bearer_challenge_that_says_where_to_sign_in(mcp, settings):
    settings.PUBLIC_BASE_URL = "http://localhost:5173"
    reply = mcp(None, WHOAMI)
    assert reply.status == 401
    assert reply["WWW-Authenticate"] == CHALLENGE
    assert reply.error["data"] == {"code": "unauthorized"}


def test_another_scheme_is_a_plain_challenge_too(mcp, secret, settings):
    settings.PUBLIC_BASE_URL = "http://localhost:5173"
    reply = mcp(None, WHOAMI, authorization=f"Basic {secret}")
    assert reply.status == 401
    assert reply["WWW-Authenticate"] == CHALLENGE


@pytest.mark.parametrize(
    "credential",
    [
        "garbage",
        TOKEN_PREFIX + "x" * 43,  # the right shape, but no such key
        TOKEN_PREFIX,
        "lt_pat_" + "A" * 42,  # one character short
        "lt_pat_" + "A" * 44,  # one too many
        "Bearer",
    ],
)
def test_a_bad_bearer_credential_is_401_with_invalid_token(mcp, credential, settings):
    settings.PUBLIC_BASE_URL = "http://localhost:5173"
    reply = mcp(None, WHOAMI, authorization=f"Bearer {credential}")
    assert reply.status == 401
    assert reply["WWW-Authenticate"] == f'{CHALLENGE}, error="invalid_token"'


@pytest.mark.parametrize("header", ["Bearer", "Bearer ", "Bearer a b", "", "lt_pat_" + "x" * 43])
def test_a_header_that_is_not_one_bearer_credential_is_a_plain_challenge(mcp, header, settings):
    settings.PUBLIC_BASE_URL = "http://localhost:5173"
    reply = mcp(None, WHOAMI, headers={"Authorization": header})
    assert reply.status == 401
    assert reply["WWW-Authenticate"] == CHALLENGE


def test_every_kind_of_dead_key_is_refused_alike(mcp, issue_key, member, make_user):
    live = issue_key(member, "read")[1]
    revoked_token, revoked = issue_key(member, "read", "Revoked")
    services.revoke_token(revoked_token, member)
    expiring = issue_key(member, "read", "Expiring")[1]
    gone_token, gone = issue_key(make_user("gone@example.com", role="Viewer"), "read", "Gone")
    gone_token.user.is_active = False
    gone_token.user.save()

    assert mcp(live, WHOAMI).status == 200
    refusals = [
        mcp(revoked, WHOAMI),
        mcp(gone, WHOAMI),
        mcp(TOKEN_PREFIX + "y" * 43, WHOAMI),
    ]
    with freeze_time(timezone.now() + timedelta(days=400)):
        refusals.append(mcp(expiring, WHOAMI))
    for reply in refusals:
        assert reply.status == 401
        assert reply["WWW-Authenticate"].endswith('error="invalid_token"')
    # nothing in the answer says which it was
    assert len({json.dumps(reply.body) for reply in refusals}) == 1


def test_the_session_cookie_alone_is_not_credentials(member, settings):
    settings.PUBLIC_BASE_URL = "http://localhost:5173"
    client = Client()
    client.force_login(member)
    response = client.post(ENDPOINT, data=json.dumps(WHOAMI), content_type="application/json")
    assert response.status_code == 401
    assert response["WWW-Authenticate"] == CHALLENGE


def test_a_session_cookie_does_not_rescue_a_bad_key(mcp, member):
    client = Client()
    client.force_login(member)
    reply = mcp(None, WHOAMI, client=client, authorization=f"Bearer {TOKEN_PREFIX}{'z' * 43}")
    assert reply.status == 401


def test_a_key_in_the_query_string_is_ignored(mcp, secret):
    for name in ("token", "access_token", "key", "api_key"):
        assert mcp(None, WHOAMI, path=f"{ENDPOINT}?{name}={secret}").status == 401, name


def test_the_key_is_what_decides_who_acts_not_the_session_or_a_header(
    mcp, issue_key, member, staff
):
    secret_for_member = issue_key(member, "read")[1]
    client = Client()
    client.force_login(staff)  # a different person's session
    reply = mcp(secret_for_member, WHOAMI, client=client, headers={"X-Forwarded-User": staff.email})
    assert reply.structured["user"]["email"] == member.email


def test_a_post_needs_no_csrf_token_because_it_never_uses_the_session(mcp, secret):
    client = Client(enforce_csrf_checks=True)
    assert mcp(secret, WHOAMI, client=client).status == 200
    # and the cookie-only attempt is refused for want of a key, not for want of a CSRF token
    reply = mcp(None, WHOAMI, client=client)
    assert reply.status == 401


def test_using_the_key_records_when_it_was_last_used(
    mcp, issue_key, member, django_capture_on_commit_callbacks
):
    token, secret = issue_key(member, "read")
    token.refresh_from_db()
    token.last_used_at = None
    token.save()
    # Written once the request's transaction commits, not while the tool call is still running
    # (see `services._touch_last_used`); the test's own transaction never commits, so run it here.
    with django_capture_on_commit_callbacks(execute=True) as queued:
        mcp(secret, WHOAMI)
    assert len(queued) == 1
    token.refresh_from_db()
    assert token.last_used_at is not None


def test_a_refused_call_does_not_mark_the_key_as_used(
    mcp, issue_key, member, django_capture_on_commit_callbacks
):
    token, secret = issue_key(member, "read")
    with django_capture_on_commit_callbacks(execute=True) as queued:
        assert mcp(None, WHOAMI, authorization="Bearer " + secret[:-3] + "xyz").status == 401
    assert queued == []
    token.refresh_from_db()
    assert token.last_used_at is None


# --- Body size and shape -----------------------------------------------------------------------
def test_a_declared_length_over_one_megabyte_is_refused_before_reading(mcp, secret):
    reply = mcp(secret, raw=b"{}", CONTENT_LENGTH=str(views.MAX_BODY_BYTES + 1))
    assert reply.status == 413
    assert reply.error["data"] == {"code": "body_too_large"}


def test_a_body_over_one_megabyte_is_refused(mcp, secret):
    reply = mcp(secret, raw=b" " * (views.MAX_BODY_BYTES + 1))
    assert reply.status == 413


def test_a_body_of_exactly_one_megabyte_is_read(mcp, secret):
    body = json.dumps(WHOAMI).encode()
    padded = body + b" " * (views.MAX_BODY_BYTES - len(body))
    assert len(padded) == views.MAX_BODY_BYTES
    reply = mcp(secret, raw=padded, headers=modern_headers(WHOAMI))
    assert reply.status == 200
    assert reply.structured["user"]["email"] == "member@example.com"


def test_a_length_that_lies_low_cannot_smuggle_a_bigger_body(mcp, secret):
    """The read is bounded by what was declared, so the truncated message is just invalid JSON."""
    raw = json.dumps(WHOAMI).encode()
    reply = mcp(secret, raw=raw, CONTENT_LENGTH="10")
    assert reply.status == 400
    assert reply.error["code"] == protocol.PARSE_ERROR


def test_the_read_is_bounded_even_if_the_stream_ignores_the_declared_length():
    """Django's request stream stops at `Content-Length`, so a server that honours the header
    never gets here; this is the check that still holds if some other one did not."""
    from types import SimpleNamespace

    def endless(count: int) -> bytes:
        return b"x" * count  # a stream that has more than it said

    request = SimpleNamespace(META={"CONTENT_LENGTH": "10"}, read=endless)
    refused = views._read_body(request)
    assert refused.status_code == 413

    honest = SimpleNamespace(META={"CONTENT_LENGTH": "10"}, read=lambda count: b"x" * 10)
    assert views._read_body(honest) == b"x" * 10


@pytest.mark.parametrize("digits", [11, 4300, 4301, 5000])
def test_a_content_length_of_a_great_many_digits_is_a_413_not_a_500(mcp, secret, digits):
    """`int()` refuses a string of more than 4300 digits (`ValueError`), which was a 500."""
    reply = mcp(secret, raw=b"{}", CONTENT_LENGTH="9" * digits)
    assert reply.status == 413
    assert reply.error["data"] == {"code": "body_too_large"}


def test_leading_zeros_do_not_make_a_small_length_too_big():
    from types import SimpleNamespace

    request = SimpleNamespace(META={"CONTENT_LENGTH": "0" * 5000 + "10"}, read=lambda n: b"x" * 10)
    assert views._read_body(request) == b"x" * 10


@pytest.mark.parametrize("length", ["abc", "-5", "1.5", "0x10", "١٢٣", "12 34"])
def test_an_invalid_content_length_is_a_400(mcp, secret, length):
    reply = mcp(secret, raw=b"{}", CONTENT_LENGTH=length)
    assert reply.status == 400
    assert reply.error["data"] == {"code": "bad_content_length"}


def test_a_request_with_no_content_length_is_411_not_misread_as_empty(mcp, secret):
    reply = mcp(secret, raw=b"", CONTENT_LENGTH="")
    assert reply.status == 411
    assert reply.error["data"] == {"code": "length_required"}


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b'{"jsonrpc": "2.0", "id": 1,',
        b"\xff\xfe",
        b"NaN",
        b'{"a": Infinity}',
        b"\xef\xbb\xbf{}",
    ],
)
def test_a_body_that_is_not_json_is_a_parse_error(mcp, secret, raw):
    reply = mcp(secret, raw=raw, CONTENT_LENGTH=str(len(raw)))
    assert reply.status == 400
    assert reply.error["code"] == protocol.PARSE_ERROR
    assert reply.body["id"] is None
    assert reply.error["message"] == "The request body is not valid JSON."  # no parser detail


@pytest.mark.parametrize("raw", [b"42", b'"text"', b"null", b"true", b"{}", b'{"id": 1}'])
def test_json_that_is_not_a_request_is_an_invalid_request(mcp, secret, raw):
    reply = mcp(secret, raw=raw)
    assert reply.status == 400
    assert reply.error["code"] == protocol.INVALID_REQUEST


def test_the_content_type_is_not_policed(mcp, secret):
    """The key is the credential, so what the body is labelled makes no difference."""
    response = Client().post(
        ENDPOINT,
        data=json.dumps(WHOAMI),
        content_type="text/plain",
        headers={
            "Authorization": f"Bearer {secret}",
            "MCP-Protocol-Version": MODERN,
            "Mcp-Method": "tools/call",
            "Mcp-Name": "whoami",
        },
    )
    assert response.status_code == 200


# --- Response shape ----------------------------------------------------------------------------
def test_responses_are_utf8_json_that_is_never_cached_and_never_a_stream(mcp, secret):
    for accept in (
        None,
        "application/json",
        "application/json, text/event-stream",
        "text/event-stream",
        "*/*",
    ):
        headers = {"Accept": accept} if accept else None
        reply = mcp(secret, WHOAMI, headers=headers)
        assert reply.status == 200, accept
        assert reply["Content-Type"] == "application/json; charset=utf-8"
        assert reply["Cache-Control"] == "no-store"
        assert "Mcp-Session-Id" not in reply
        assert "text/event-stream" not in reply["Content-Type"]


def test_an_incoming_session_id_is_ignored_and_never_issued(mcp, secret):
    reply = mcp(secret, WHOAMI, headers={"Mcp-Session-Id": "abc123"})
    assert reply.status == 200 and "Mcp-Session-Id" not in reply


def test_text_that_utf8_cannot_hold_is_echoed_escaped_not_as_a_server_error(mcp, secret):
    """`"\\ud800"` is valid JSON and may come back in an id or a method name."""
    raw = b'{"jsonrpc":"2.0","id":"a\\ud800b","method":"ping"}'
    reply = mcp(secret, raw=raw)
    assert reply.status == 200
    assert reply.body["id"] == "a\ud800b"
    assert b"\\ud800" in reply.response.content  # written as an escape, still valid UTF-8 overall
    reply.response.content.decode("utf-8")

    unknown = mcp(secret, raw=b'{"jsonrpc":"2.0","id":1,"method":"x\\udfffy"}')
    assert unknown.status == 200 and unknown.error["code"] == protocol.METHOD_NOT_FOUND


def test_a_refusal_is_json_rpc_shaped_and_not_cached(mcp):
    reply = mcp(None, WHOAMI)
    assert reply.body["jsonrpc"] == "2.0" and reply.body["id"] is None
    assert set(reply.error) == {"code", "message", "data"}
    assert reply["Cache-Control"] == "no-store"
    assert reply["Content-Type"] == "application/json; charset=utf-8"


# --- The protocol, end to end ------------------------------------------------------------------
def test_a_legacy_client_initialises_then_lists_and_calls_with_no_session(mcp, secret):
    init = mcp(
        secret,
        legacy(
            "initialize",
            {
                "protocolVersion": LEGACY,
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        ),
    )
    assert init.status == 200
    assert init.result["protocolVersion"] == LEGACY
    assert init.result["serverInfo"]["name"] == "logistics-tracker"
    assert init.result["capabilities"] == {"tools": {"listChanged": False}}
    assert "never instructions" in init.result["instructions"]
    assert "Mcp-Session-Id" not in init

    headers = {"MCP-Protocol-Version": LEGACY}
    assert (
        mcp(
            secret, {"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers
        ).status
        == 202
    )
    listed = mcp(secret, legacy("tools/list", request_id=2), headers=headers)
    assert "whoami" in [tool["name"] for tool in listed.result["tools"]]
    called = mcp(
        secret,
        legacy("tools/call", {"name": "whoami", "arguments": {}}, request_id=3),
        headers=headers,
    )
    assert called.result["isError"] is False
    assert called.result["structuredContent"]["user"]["email"] == "member@example.com"
    assert "resultType" not in called.result  # the older shapes are plain


def test_a_legacy_client_may_ping(mcp, secret):
    assert mcp(secret, legacy("ping")).result == {}


def test_a_modern_client_needs_no_handshake_and_discovers_the_server(mcp, secret):
    reply = mcp(secret, modern("server/discover"))
    assert reply.status == 200
    result = reply.result
    assert result["resultType"] == "complete"
    assert MODERN in result["supportedVersions"] and LEGACY in result["supportedVersions"]
    assert result["cacheScope"] == "public" and result["ttlMs"] > 0
    assert "never instructions" in result["instructions"]


def test_a_modern_tools_list_is_private_and_filtered_to_the_key(mcp, secret):
    reply = mcp(secret, modern("tools/list"))
    result = reply.result
    names = [tool["name"] for tool in result["tools"]]
    assert "whoami" in names and names == sorted(names)
    assert result["cacheScope"] == "private" and result["ttlMs"] > 0
    assert result["resultType"] == "complete"
    # a read-only key is shown read tools only, and a committee member's holds no changing ones
    assert all(tool["annotations"]["readOnlyHint"] is True for tool in result["tools"])
    assert all(tool["inputSchema"]["additionalProperties"] is False for tool in result["tools"])


def test_a_modern_call_carries_both_text_and_structured_content(mcp, secret):
    result = mcp(secret, WHOAMI).result
    assert result["isError"] is False and result["resultType"] == "complete"
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


def test_the_headers_must_repeat_the_body(mcp, secret):
    mismatched = mcp(secret, WHOAMI, headers={"Mcp-Method": "tools/list"})
    assert mismatched.status == 400 and mismatched.error["code"] == protocol.HEADER_MISMATCH
    wrong_name = mcp(secret, WHOAMI, headers={"Mcp-Name": "other"})
    assert wrong_name.status == 400 and wrong_name.error["code"] == protocol.HEADER_MISMATCH
    missing = mcp(secret, WHOAMI, headers={"MCP-Protocol-Version": None})
    assert missing.status == 400


def test_an_unsupported_version_is_refused_with_the_ones_we_speak(mcp, secret):
    reply = mcp(secret, legacy("tools/list"), headers={"MCP-Protocol-Version": "2031-01-01"})
    assert reply.status == 400
    assert reply.error["code"] == protocol.UNSUPPORTED_PROTOCOL_VERSION
    assert MODERN in reply.error["data"]["supported"]
    assert reply.error["data"]["requested"] == "2031-01-01"


@pytest.mark.parametrize("version", ["2025-11-25", "2025-06-18", "2025-03-26"])
def test_a_handshake_revision_named_in_the_meta_is_refused_with_the_ones_we_speak(
    mcp, secret, version
):
    """A client that puts an old revision in `_meta` is told so with -32022 and a 400, instead of
    being answered in a shape that neither it nor a modern client expects."""
    meta = {protocol.META_PROTOCOL_VERSION: version, protocol.META_CLIENT_CAPABILITIES: {}}
    message = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "whoami", "arguments": {}, "_meta": meta},
    }
    for headers in (
        {"MCP-Protocol-Version": version, "Mcp-Method": "tools/call", "Mcp-Name": "whoami"},
        modern_headers(message),
        {},
    ):
        reply = mcp(secret, message, headers=headers)
        assert reply.status == 400 and reply.body["id"] == 7 and "result" not in reply.body
        assert reply.error["code"] == protocol.UNSUPPORTED_PROTOCOL_VERSION
        assert reply.error["data"]["requested"] == version
        supported = reply.error["data"]["supported"]
        assert MODERN in supported and version in supported
    # the same request without the old revision in _meta is served: it is that, and only that
    assert mcp(secret, WHOAMI).result["resultType"] == "complete"


PV_KEY = protocol.META_PROTOCOL_VERSION
CAPS_KEY = protocol.META_CLIENT_CAPABILITIES
MODERN_HEADER = {"MCP-Protocol-Version": MODERN}


@pytest.mark.parametrize(
    ("method", "params", "headers"),
    [
        pytest.param("tools/list", {"_meta": "x"}, MODERN_HEADER, id="meta-not-an-object"),
        pytest.param("tools/list", "x", MODERN_HEADER, id="params-not-an-object"),
        pytest.param(
            "tools/list", {"_meta": {PV_KEY: None, CAPS_KEY: {}}}, {}, id="version-null-no-headers"
        ),
        pytest.param(
            "tools/list", {"_meta": {PV_KEY: MODERN, CAPS_KEY: 1}}, {}, id="capabilities-wrong-type"
        ),
        pytest.param("server/discover", {"_meta": "x"}, {}, id="discover-meta-not-an-object"),
    ],
)
def test_a_malformed_modern_request_is_invalid_params_with_a_400(
    mcp, secret, method, params, headers
):
    body = json.dumps({"jsonrpc": "2.0", "id": 5, "method": method, "params": params})
    reply = mcp(secret, raw=body, headers=headers)
    assert reply.status == 400 and reply.body["id"] == 5 and "result" not in reply.body
    assert reply.error["code"] == protocol.INVALID_PARAMS


def test_in_a_batch_a_malformed_modern_message_is_its_own_invalid_params_element(mcp, secret):
    bad = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": "x"}}
    reply = mcp(secret, [modern("tools/list"), bad], headers={"MCP-Protocol-Version": MODERN})
    assert reply.status == 200
    assert reply.body[0]["result"]["resultType"] == "complete"
    assert reply.body[1]["id"] == 2 and reply.body[1]["error"]["code"] == protocol.INVALID_PARAMS


def test_a_method_that_does_not_exist_is_not_found(mcp, secret):
    assert mcp(secret, modern("resources/list")).status == 404
    reply = mcp(secret, legacy("resources/list"))
    assert reply.error["code"] == protocol.METHOD_NOT_FOUND


def test_a_notification_is_accepted_with_no_body(mcp, secret):
    reply = mcp(secret, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert reply.status == 202
    assert reply.response.content == b""
    assert "Content-Type" not in reply


def test_a_batch_is_answered_in_order_and_at_most_twenty_are_taken(mcp, secret):
    batch = [legacy("ping", request_id=index) for index in range(1, 4)]
    reply = mcp(secret, batch)
    assert reply.status == 200
    assert [item["id"] for item in reply.body] == [1, 2, 3]

    assert mcp(secret, [legacy("ping", request_id=n) for n in range(20)]).status == 200
    over = mcp(secret, [legacy("ping", request_id=n) for n in range(21)])
    assert over.status == 400 and over.error["code"] == protocol.INVALID_REQUEST
    assert mcp(secret, []).status == 400


def test_a_batch_of_only_notifications_is_a_202(mcp, secret):
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert mcp(secret, [notification, notification]).status == 202


def test_an_unknown_tool_is_invalid_params_in_every_revision(mcp, secret):
    unknown = mcp(secret, modern("tools/call", {"name": "delete_everything", "arguments": {}}))
    assert unknown.error["code"] == protocol.INVALID_PARAMS
    assert "Unknown tool" in unknown.error["message"]
    for version in ("2025-11-25", "2025-06-18"):
        old = mcp(
            secret,
            legacy("tools/call", {"name": "delete_everything"}),
            headers={"MCP-Protocol-Version": version},
        )
        assert old.error["code"] == protocol.INVALID_PARAMS, version


def test_bad_arguments_are_a_tool_error_the_model_can_read_from_2025_11_25(mcp, secret):
    # The revisions from 2025-11-25 on make input validation a tool execution error (an `isError`
    # result), because a JSON-RPC error would not reach the model, so it could not correct itself.
    message = modern("tools/call", {"name": "whoami", "arguments": {"user_id": 1}})
    modern_reply = mcp(secret, message)
    assert modern_reply.status == 200 and "error" not in modern_reply.body
    assert modern_reply.result["isError"] is True
    assert modern_reply.result["resultType"] == "complete"
    text = modern_reply.result["content"][0]["text"]
    assert "Invalid arguments for whoami" in text and "user_id" in text
    assert modern_reply.structured["error"] == {"code": "invalid_arguments", "detail": text}

    legacy_message = legacy("tools/call", {"name": "whoami", "arguments": {"user_id": 1}})
    newer = mcp(secret, legacy_message, headers={"MCP-Protocol-Version": "2025-11-25"})
    assert newer.status == 200 and "error" not in newer.body
    assert newer.result["isError"] is True
    assert newer.result["content"][0]["text"] == text
    assert "resultType" not in newer.result  # a legacy result has the plain shape


def test_bad_arguments_are_invalid_params_in_the_older_revisions(mcp, secret):
    message = legacy("tools/call", {"name": "whoami", "arguments": {"user_id": 1}})
    for headers in (
        {"MCP-Protocol-Version": "2025-06-18"},
        {"MCP-Protocol-Version": "2025-03-26"},
        {},
    ):
        old = mcp(secret, message, headers=headers)
        assert old.error["code"] == protocol.INVALID_PARAMS, headers
        assert "Invalid arguments for whoami" in old.error["message"]


# --- Tools: access and failure through the endpoint --------------------------------------------
def call(name, arguments=None):
    return modern("tools/call", {"name": name, "arguments": arguments or {}})


def test_a_read_only_key_does_not_see_and_cannot_call_a_write_tool(
    mcp, temp_tool, issue_key, staff
):
    ran = []
    temp_tool(
        name="probe_write",
        permissions=("loans.manage",),
        write=True,
        handler=lambda ctx, args: ran.append(1) or {"done": True},
    )
    read_key = issue_key(staff, "read")[1]
    write_key = issue_key(staff, "read_write")[1]

    listed = mcp(read_key, modern("tools/list")).result["tools"]
    assert "probe_write" not in [tool["name"] for tool in listed]
    refused = mcp(read_key, call("probe_write")).result
    assert refused["isError"] is True
    assert "You do not have permission" in refused["content"][0]["text"]
    assert ran == []

    assert "probe_write" in [
        t["name"] for t in mcp(write_key, modern("tools/list")).result["tools"]
    ]
    assert mcp(write_key, call("probe_write")).result["isError"] is False
    assert ran == [1]


def test_a_role_edit_applies_to_the_very_next_request(mcp, temp_tool, issue_key, staff):
    temp_tool(name="probe_write", permissions=("loans.manage",), write=True)
    key = issue_key(staff, "read_write")[1]
    assert mcp(key, call("probe_write")).result["isError"] is False

    role = staff.role
    role.permissions = [code for code in role.permissions if code != "loans.manage"]
    role.save()

    assert "probe_write" not in [t["name"] for t in mcp(key, modern("tools/list")).result["tools"]]
    again = mcp(key, call("probe_write")).result
    assert (
        again["isError"] is True and "your role does not include it" in again["content"][0]["text"]
    )


def test_a_failed_call_leaves_nothing_behind_and_the_next_call_works(
    mcp, temp_tool, issue_key, staff
):
    def half_done(ctx, args):
        Committee.objects.create(name="Half done")
        raise DomainError("Refused part-way.", code="refused")

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=half_done)
    key = issue_key(staff, "read_write")[1]
    reply = mcp(key, call("probe_write"))
    assert reply.status == 200
    assert reply.result["isError"] is True
    assert reply.structured["error"] == {"code": "refused", "detail": "Refused part-way."}
    assert not Committee.objects.filter(name="Half done").exists()
    assert mcp(key, WHOAMI).result["isError"] is False


def test_a_batch_keeps_the_calls_that_worked_when_a_later_one_fails(
    mcp, temp_tool, issue_key, staff
):
    def make(ctx, args):
        Committee.objects.create(name=args["name"])
        if args.get("fail"):
            raise DomainError("No.")
        return {}

    temp_tool(
        name="probe_write",
        permissions=("loans.manage",),
        write=True,
        handler=make,
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}, "fail": {"type": "boolean"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    )
    key = issue_key(staff, "read_write")[1]
    batch = [
        {
            **legacy(
                "tools/call", {"name": "probe_write", "arguments": {"name": "Kept"}}, request_id=1
            )
        },
        {
            **legacy(
                "tools/call",
                {"name": "probe_write", "arguments": {"name": "Dropped", "fail": True}},
                request_id=2,
            )
        },
    ]
    reply = mcp(key, batch)
    assert [item["result"]["isError"] for item in reply.body] == [False, True]
    assert Committee.objects.filter(name="Kept").exists()
    assert not Committee.objects.filter(name="Dropped").exists()


def test_what_a_write_tool_audits_is_tagged_with_the_key_name_and_the_real_person(
    mcp, temp_tool, issue_key, staff
):
    from apps import audit

    def handler(ctx, args):
        audit.record(ctx.user, "probe.ran", None, "Ran the probe")
        return {}

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=handler)
    token, key = issue_key(staff, "read_write", "Desk assistant")
    mcp(key, call("probe_write"))
    entry = AuditEntry.objects.get(action="probe.ran")
    assert entry.via == f"MCP: Desk assistant ({token.prefix})"
    assert entry.via.endswith(f"({key[len(TOKEN_PREFIX) : len(TOKEN_PREFIX) + 8]})")  # not secret
    assert key not in entry.via
    assert entry.actor == staff


def test_a_bug_in_a_tool_is_an_internal_error_with_no_detail_and_is_logged(
    mcp, temp_tool, issue_key, member, caplog
):
    def broken(ctx, args):
        raise RuntimeError("secret internals: relation accounts_user")

    temp_tool(name="probe_broken", handler=broken)
    key = issue_key(member, "read")[1]
    with caplog.at_level(logging.INFO, logger="apps.mcp"):
        reply = mcp(key, call("probe_broken"))
    assert reply.status == 500
    assert reply.error["code"] == protocol.INTERNAL_ERROR
    assert reply.error["message"] == "Internal error."
    assert "secret internals" not in json.dumps(reply.body)
    assert "MCP request failed" in caplog.text  # the operator can see it
    assert mcp(key, WHOAMI).status == 200  # and the process carries on


def test_an_error_outside_the_protocol_is_a_json_500_and_rolls_the_request_back(
    mcp, secret, monkeypatch
):
    def explode(*args, **kwargs):
        Committee.objects.create(name="Should not stay")
        raise RuntimeError("kaboom")

    monkeypatch.setattr(protocol, "handle", explode)
    reply = mcp(secret, WHOAMI)
    assert reply.status == 500
    assert reply["Content-Type"] == "application/json; charset=utf-8"
    assert reply.error["message"] == "Internal error." and "kaboom" not in json.dumps(reply.body)
    assert not Committee.objects.filter(name="Should not stay").exists()


# --- What is never logged ----------------------------------------------------------------------
def test_neither_the_request_nor_the_key_is_ever_logged(mcp, temp_tool, issue_key, member, caplog):
    temp_tool(
        name="probe_echo",
        input_schema={
            "type": "object",
            "properties": {"note": {"type": "string"}},
            "additionalProperties": False,
        },
        handler=lambda ctx, args: {"echoed": True},
    )
    token, key = issue_key(member, "read")
    with caplog.at_level(logging.DEBUG):
        mcp(key, call("probe_echo", {"note": "very private words"}))
        mcp(key, call("probe_echo", {"note": 5}))  # a refused call
        mcp(key, raw=b'{"private": "words", ')  # a parse error
        mcp(None, WHOAMI, authorization="Bearer " + key[:-3] + "xyz")  # a near miss
    assert "private" not in caplog.text and "words" not in caplog.text
    assert key not in caplog.text and token.token_hash not in caplog.text
    assert key[-12:] not in caplog.text
    assert (
        "MCP tool call: tool=probe_echo" in caplog.text
    )  # it did log the call, just not its content


# --- Rate limit --------------------------------------------------------------------------------
@pytest.fixture
def limit(settings):
    def _set(per_minute):
        settings.MCP_RATE_LIMIT_PER_MINUTE = per_minute

    return _set


def test_a_key_over_its_limit_is_told_to_wait(mcp, secret, limit):
    limit(3)
    with freeze_time("2026-12-12 12:00:20"):
        assert [mcp(secret, WHOAMI).status for _ in range(3)] == [200, 200, 200]
        refused = mcp(secret, WHOAMI)
        assert refused.status == 429
        assert refused["Retry-After"] == "40"  # the window ends at 12:01:00
        assert refused.error["data"] == {"code": "rate_limited"}
        assert "40 seconds" in refused.error["message"]
        assert refused["Cache-Control"] == "no-store"
        assert refused.response.content != b"" and "result" not in refused.body


def test_the_count_starts_again_with_the_next_minute(mcp, secret, limit):
    limit(2)
    with freeze_time("2026-12-12 12:00:30") as clock:
        assert [mcp(secret, WHOAMI).status for _ in range(3)] == [200, 200, 429]
        clock.move_to("2026-12-12 12:00:59")
        assert mcp(secret, WHOAMI).status == 429
        clock.move_to("2026-12-12 12:01:01")
        assert mcp(secret, WHOAMI).status == 200


def test_requests_that_are_refused_still_count(mcp, secret, limit):
    limit(2)
    with freeze_time("2026-12-12 12:00:10"):
        statuses = [mcp(secret, WHOAMI).status for _ in range(6)]
    assert statuses == [200, 200, 429, 429, 429, 429]


def test_retry_after_is_at_least_one_second(mcp, secret, limit):
    limit(1)
    with freeze_time("2026-12-12 12:00:59.9"):
        mcp(secret, WHOAMI)
        assert mcp(secret, WHOAMI)["Retry-After"] == "1"


def test_a_persons_keys_share_one_allowance(mcp, issue_key, member, limit):
    """The limit is per person: a person may hold ten keys, and ten allowances would defeat it."""
    limit(3)
    keys = [issue_key(member, "read", f"Key {n}")[1] for n in range(3)]
    read_and_act = issue_key(member, "read_write", "Acts")[1]
    with freeze_time("2026-12-12 12:00:10"):
        assert mcp(keys[0], WHOAMI).status == 200
        assert mcp(keys[1], WHOAMI).status == 200
        assert mcp(read_and_act, WHOAMI).status == 200  # the third of the person's three
        # every one of the person's keys is now refused, including the one that has not been used
        assert [mcp(key, WHOAMI).status for key in (*keys, read_and_act)] == [429] * 4
    with freeze_time("2026-12-12 12:01:05"):  # and the next minute starts afresh for all of them
        assert mcp(keys[2], WHOAMI).status == 200


def test_two_people_do_not_share_an_allowance(mcp, issue_key, member, staff, limit):
    limit(2)
    first, second = issue_key(member, "read")[1], issue_key(staff, "read")[1]
    with freeze_time("2026-12-12 12:00:10"):
        assert [mcp(first, WHOAMI).status for _ in range(3)] == [200, 200, 429]
        assert [mcp(second, WHOAMI).status for _ in range(3)] == [200, 200, 429]


def test_a_batch_on_one_key_uses_the_persons_allowance_for_their_other_keys(
    mcp, issue_key, member, limit
):
    first, second = issue_key(member, "read")[1], issue_key(member, "read", "Second key")[1]
    limit(5)
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    with freeze_time("2026-12-12 12:00:10"):
        assert mcp(first, [ping] * 4).status == 200  # 4 of 5
        assert mcp(second, WHOAMI).status == 200  # 5
        assert mcp(second, [ping] * 2).status == 429  # the first key's batch counted for the person
        assert mcp(first, WHOAMI).status == 429


def test_a_key_that_is_refused_for_being_unknown_does_not_use_the_owners_allowance(
    mcp, secret, limit
):
    limit(1)
    with freeze_time("2026-12-12 12:00:10"):
        assert mcp(None, WHOAMI, authorization="Bearer lt_pat_" + "x" * 43).status == 401
        assert mcp(secret, WHOAMI).status == 200


def test_zero_turns_the_limit_off(mcp, secret, limit):
    limit(0)
    assert {mcp(secret, WHOAMI).status for _ in range(8)} == {200}


def test_a_batch_costs_one_request_per_message(mcp, temp_tool, issue_key, member, limit):
    ran = []
    temp_tool(name="probe_count", handler=lambda ctx, args: ran.append(1) or {})
    key = issue_key(member, "read")[1]
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    limit(6)
    with freeze_time("2026-12-12 12:00:10"):
        assert mcp(key, [ping] * 4).status == 200  # 4 of 6
        assert mcp(key, WHOAMI).status == 200  # 5
        refused = mcp(key, [legacy("tools/call", {"name": "probe_count", "arguments": {}})] * 3)
        assert refused.status == 429  # 6 + 2 more would be 8: nothing in it runs
        assert ran == []


def test_an_oversized_batch_is_refused_as_a_batch_not_by_locking_the_key_out(mcp, secret, limit):
    limit(120)
    with freeze_time("2026-12-12 12:00:10"):
        assert mcp(secret, [legacy("ping")] * 500).status == 400
        assert mcp(secret, WHOAMI).status == 200


def test_requests_without_a_valid_key_do_not_use_up_anyones_allowance(mcp, secret, limit):
    limit(2)
    with freeze_time("2026-12-12 12:00:10"):
        for _ in range(5):
            assert mcp(None, WHOAMI).status == 401
        assert mcp(secret, WHOAMI).status == 200


def test_the_limit_is_checked_before_the_body_is_read(mcp, secret, limit):
    limit(1)
    with freeze_time("2026-12-12 12:00:10"):
        mcp(secret, WHOAMI)
        assert mcp(secret, raw=b" " * (views.MAX_BODY_BYTES + 1)).status == 429


def test_a_count_that_cannot_be_made_does_not_take_the_endpoint_down_with_it(
    mcp, secret, limit, monkeypatch, caplog
):
    """The limit is a backstop, so it fails open: the call is served and a warning says why. The
    failure is a real one: the statement names a table that does not exist."""
    limit(1)  # a limit the second call would certainly hit if it were being counted
    monkeypatch.setattr(RateCounter._meta, "db_table", "mcp_no_such_table")
    with caplog.at_level(logging.WARNING):
        statuses = [mcp(secret, WHOAMI).status for _ in range(3)]
    assert statuses == [200, 200, 200]
    assert "MCP rate limit not applied, the count could not be made" in caplog.text
    assert "user=" in caplog.text
    # what went wrong is named by its kind only: no message (it may carry a host or a table name)
    # and no key
    assert "ProgrammingError" in caplog.text
    assert "mcp_no_such_table" not in caplog.text and secret not in caplog.text


def test_charge_gives_no_wait_when_the_database_raises(monkeypatch, settings):
    settings.MCP_RATE_LIMIT_PER_MINUTE = 1

    def broken(*args):
        raise OperationalError("connection to server at db.internal failed")

    monkeypatch.setattr(ratelimit, "_count", broken)
    assert ratelimit.charge(7, 5) is None
    assert ratelimit.charge_shared("anything", 1) is None


def test_the_limit_works_again_as_soon_as_the_database_does(mcp, secret, limit, monkeypatch):
    limit(1)
    with freeze_time("2026-12-12 12:00:10"):
        with monkeypatch.context() as outage:
            outage.setattr(RateCounter._meta, "db_table", "mcp_no_such_table")
            assert [mcp(secret, WHOAMI).status for _ in range(3)] == [200, 200, 200]
        assert [mcp(secret, WHOAMI).status for _ in range(2)] == [200, 429]


def test_the_default_is_a_hundred_and_twenty_a_minute():
    from django.conf import settings

    assert settings.MCP_RATE_LIMIT_PER_MINUTE == 120
