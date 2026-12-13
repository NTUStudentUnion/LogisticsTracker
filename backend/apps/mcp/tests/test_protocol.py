"""The JSON-RPC and MCP envelope, tested without Django: `protocol.py` takes a parsed body, three
header values and a fake application, and returns the status and body to send."""

import base64
import json

import pytest

from apps.mcp import protocol
from apps.mcp.protocol import (
    HEADER_MISMATCH,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    LATEST_VERSION,
    MAX_BATCH,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SUPPORTED_VERSIONS,
    UNSUPPORTED_PROTOCOL_VERSION,
    InvalidArguments,
    ProtocolError,
    Transport,
)

PV = protocol.META_PROTOCOL_VERSION
CAPS = protocol.META_CLIENT_CAPABILITIES
SERVER_INFO = {"name": "fake-server", "version": "9.9"}
ECHO_TOOL = {"name": "echo", "description": "Echo", "inputSchema": {"type": "object"}}
OK_RESULT = {"content": [{"type": "text", "text": "ok"}], "isError": False}
BAD_ARGUMENTS_TEXT = "Invalid arguments for picky: limit: 999 is greater than the maximum of 50"
BAD_ARGUMENTS_RESULT = {
    "content": [{"type": "text", "text": BAD_ARGUMENTS_TEXT}],
    "structuredContent": {"error": {"code": "invalid_arguments", "detail": BAD_ARGUMENTS_TEXT}},
    "isError": True,
}


class FakeServer:
    """Stands in for the application: records what it is asked and can be told to fail."""

    def __init__(self):
        self.calls = []

    def server_info(self):
        return SERVER_INFO

    def instructions(self):
        return "Be careful."

    def list_tools(self):
        return [ECHO_TOOL]

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "boom":
            raise RuntimeError("secret table name leaked")
        if name == "missing":
            raise ProtocolError(INVALID_PARAMS, "Unknown tool: missing")
        if name == "picky":
            raise InvalidArguments(BAD_ARGUMENTS_TEXT, BAD_ARGUMENTS_RESULT)
        return OK_RESULT


@pytest.fixture
def server():
    return FakeServer()


# --- Message builders --------------------------------------------------------------------------
def legacy(method, request_id=1, **params):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params:
        message["params"] = params
    return message


def modern(method, request_id=1, *, meta=None, **params):
    meta = {PV: LATEST_VERSION, CAPS: {}} if meta is None else meta
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": {**params, "_meta": meta},
    }


def headers(method=None, name=None, version=LATEST_VERSION):
    return Transport(protocol_version=version, method=method, name=name)


def run(payload, server, transport=None, **kwargs):
    return protocol.handle(payload, server, transport, **kwargs)


def error_of(reply):
    return reply.body["error"]


# --- Parsing -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b'{"jsonrpc": "2.0"',
        b"\xff\xfe\x00",  # not UTF-8
        b'{"a": NaN}',
        b'{"a": Infinity}',
        b"\xef\xbb\xbf{}",  # a byte-order mark
        b"[" * 100_000,  # nested far deeper than the parser can follow
    ],
)
def test_a_body_that_is_not_json_is_a_parse_error_with_no_detail(raw):
    with pytest.raises(ProtocolError) as caught:
        protocol.parse(raw)
    assert (caught.value.code, caught.value.http_status) == (PARSE_ERROR, 400)
    assert "Expecting" not in caught.value.message  # the parser's own words are never echoed


def test_json_is_parsed_from_bytes_or_text():
    assert protocol.parse(b'{"a": [1, 2.5, null, "\xc3\xa9"]}') == {"a": [1, 2.5, None, "é"]}
    assert protocol.parse('{"a": 1}') == {"a": 1}


# --- Invalid requests --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "payload",
    [
        "a string",
        42,
        None,
        {},
        {"jsonrpc": "1.0", "id": 1, "method": "ping"},
        {"id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": 1},
        {"jsonrpc": "2.0", "id": 1, "method": 5},
        {"jsonrpc": "2.0", "id": 1, "method": ""},
        {"jsonrpc": "2.0", "id": None, "method": "ping"},  # MCP forbids a null id
        {"jsonrpc": "2.0", "id": True, "method": "ping"},
        {"jsonrpc": "2.0", "id": 1.5, "method": "ping"},
        {"jsonrpc": "2.0", "id": [1], "method": "ping"},
        {"jsonrpc": "2.0", "id": {"a": 1}, "method": "ping"},
    ],
)
def test_invalid_requests_are_answered_with_32600_and_http_400(server, payload):
    reply = run(payload, server)
    assert reply.status == 400
    assert error_of(reply)["code"] == INVALID_REQUEST
    assert reply.body["jsonrpc"] == "2.0"
    # The id comes back when the message had a usable one, so a client can match the error to it.
    usable = isinstance(payload, dict) and payload.get("id") == 1 and payload["id"] is not True
    assert reply.body["id"] == (1 if usable else None)


def test_an_invalid_request_with_a_usable_id_still_gets_that_id_back(server):
    reply = run({"jsonrpc": "2.0", "id": "abc", "method": ""}, server)
    assert reply.body["id"] == "abc"
    assert error_of(reply)["code"] == INVALID_REQUEST


@pytest.mark.parametrize("params", [[], [1, 2], "x", 5, True])
def test_params_that_are_not_an_object_are_invalid_params(server, params):
    reply = run({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": params}, server)
    assert error_of(reply)["code"] == INVALID_PARAMS


@pytest.mark.parametrize("request_id", [1, 0, -5, "7", "a-uuid-like-string"])
def test_the_id_is_echoed_exactly(server, request_id):
    reply = run(legacy("ping", request_id), server)
    assert reply == protocol.Reply(200, {"jsonrpc": "2.0", "id": request_id, "result": {}})


# --- Notifications and responses ---------------------------------------------------------------
@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
        {"jsonrpc": "2.0", "method": "anything/at/all"},
        {"jsonrpc": "2.0", "id": 3, "result": {}},  # a client answering a request we never sent
        {"jsonrpc": "2.0", "id": "x", "error": {"code": -1, "message": "no"}},
    ],
)
def test_notifications_and_client_responses_are_accepted_with_no_body(server, message):
    assert run(message, server) == protocol.Reply(202, None)
    assert server.calls == []


def test_a_notification_is_not_held_to_the_modern_header_rules(server):
    reply = run({"jsonrpc": "2.0", "method": "notifications/initialized"}, server, headers())
    assert reply.status == 202


# --- Legacy: initialize, ping and the version header -------------------------------------------
@pytest.mark.parametrize("version", ["2025-11-25", "2025-06-18", "2025-03-26"])
def test_initialize_echoes_a_legacy_version_the_client_asks_for(server, version):
    reply = run(
        legacy("initialize", protocolVersion=version, capabilities={}, clientInfo={}), server
    )
    assert reply.status == 200
    result = reply.body["result"]
    assert result["protocolVersion"] == version
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"] == SERVER_INFO
    assert result["instructions"] == "Be careful."
    assert "resultType" not in result  # legacy results are the plain shapes


@pytest.mark.parametrize(
    "asked", ["2024-11-05", "1900-01-01", "garbage", "2026-07-28", "2099-01-01"]
)
def test_initialize_answers_with_our_newest_legacy_version_otherwise(server, asked):
    reply = run(legacy("initialize", protocolVersion=asked), server)
    assert reply.body["result"]["protocolVersion"] == "2025-11-25"


@pytest.mark.parametrize("params", [{}, {"protocolVersion": 5}, {"protocolVersion": ""}])
def test_initialize_needs_the_clients_version(server, params):
    reply = run(legacy("initialize", **params), server)
    assert error_of(reply)["code"] == INVALID_PARAMS


def test_ping_answers_with_an_empty_object(server):
    assert run(legacy("ping"), server).body["result"] == {}


def test_legacy_requests_need_no_handshake_first(server):
    """No sessions: a client that never sent `initialize` is served all the same."""
    reply = run(legacy("tools/list"), server)
    assert reply.body["result"] == {"tools": [ECHO_TOOL]}


@pytest.mark.parametrize("version", [None, "2025-03-26", "2025-06-18", "2025-11-25"])
def test_legacy_tools_list_has_the_plain_shape_at_every_legacy_version(server, version):
    reply = run(legacy("tools/list"), server, Transport(protocol_version=version))
    assert reply.status == 200
    assert reply.body["result"] == {"tools": [ECHO_TOOL]}  # no resultType, no cache hints


@pytest.mark.parametrize("version", ["2024-11-05", "garbage", "", "2099-01-01", "2025-06-18 "])
def test_an_unsupported_version_header_is_a_400_listing_what_we_speak(server, version):
    reply = run(legacy("tools/list", 9), server, Transport(protocol_version=version))
    assert reply.status == 400
    assert reply.body["id"] == 9
    error = error_of(reply)
    assert error["code"] == UNSUPPORTED_PROTOCOL_VERSION
    assert error["data"]["supported"] == list(SUPPORTED_VERSIONS)
    assert error["data"]["requested"] == version
    assert server.calls == []


def test_an_unsupported_version_header_also_refuses_a_batch_and_a_notification(server):
    bad = Transport(protocol_version="2024-11-05")
    batch = run([legacy("ping")], server, bad)
    assert batch.status == 400 and error_of(batch)["code"] == UNSUPPORTED_PROTOCOL_VERSION
    notification = run({"jsonrpc": "2.0", "method": "notifications/initialized"}, server, bad)
    assert notification.status == 400


def test_a_very_long_version_header_is_not_echoed_whole(server):
    reply = run(legacy("ping"), server, Transport(protocol_version="v" * 5000))
    assert len(error_of(reply)["data"]["requested"]) <= 100


def test_a_modern_version_header_without_the_modern_meta_is_a_400(server):
    reply = run(legacy("tools/list"), server, headers("tools/list"))
    assert reply.status == 400
    assert error_of(reply)["code"] == INVALID_PARAMS


# --- Unknown methods ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "method", ["resources/list", "prompts/list", "logging/setLevel", "completion/complete", "x"]
)
def test_a_legacy_unknown_method_is_32601_in_a_200(server, method):
    reply = run(legacy(method), server)
    assert (reply.status, error_of(reply)["code"]) == (200, METHOD_NOT_FOUND)


@pytest.mark.parametrize("method", ["resources/list", "prompts/list", "ping", "initialize", "x"])
def test_a_modern_unknown_method_is_32601_in_a_404(server, method):
    """404 plus the JSON-RPC body tells a modern server from an old one with no such endpoint.
    `ping` and `initialize` were removed from the modern revision."""
    reply = run(modern(method), server, headers(method))
    assert (reply.status, error_of(reply)["code"]) == (404, METHOD_NOT_FOUND)


def test_a_very_long_method_name_is_not_echoed_whole(server):
    reply = run(legacy("m" * 5000), server)
    assert len(error_of(reply)["message"]) < 200


# --- Modern: per-request metadata --------------------------------------------------------------
def test_modern_tools_list_carries_the_result_type_server_identity_and_cache_hints(server):
    reply = run(modern("tools/list"), server, headers("tools/list"))
    assert reply.status == 200
    assert reply.body == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "resultType": "complete",
            "tools": [ECHO_TOOL],
            "_meta": {protocol.META_SERVER_INFO: SERVER_INFO},
            "ttlMs": 60_000,
            "cacheScope": "private",
        },
    }


def test_modern_tools_call_carries_the_result_type_and_identity_but_no_cache_hints(server):
    message = modern("tools/call", name="echo", arguments={"x": 1})
    reply = run(message, server, headers("tools/call", "echo"))
    result = reply.body["result"]
    assert result["resultType"] == "complete"
    assert result["content"] == OK_RESULT["content"] and result["isError"] is False
    assert result["_meta"] == {protocol.META_SERVER_INFO: SERVER_INFO}
    assert "ttlMs" not in result and "cacheScope" not in result
    assert server.calls == [("echo", {"x": 1})]


def test_a_tool_result_is_not_changed_for_the_next_caller(server):
    run(modern("tools/call", name="echo"), server, headers("tools/call", "echo"))
    assert OK_RESULT == {"content": [{"type": "text", "text": "ok"}], "isError": False}


def test_discover_lists_the_versions_capabilities_identity_and_guidance(server):
    reply = run(modern("server/discover"), server, headers("server/discover"))
    assert reply.body["result"] == {
        "resultType": "complete",
        "supportedVersions": ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26"],
        "capabilities": {"tools": {"listChanged": False}},
        "_meta": {protocol.META_SERVER_INFO: SERVER_INFO},
        "instructions": "Be careful.",
        "ttlMs": 300_000,
        "cacheScope": "public",
    }


@pytest.mark.parametrize(
    ("message", "transport"),
    [
        (legacy("server/discover"), None),  # bare: how a client finds out what we speak
        (legacy("server/discover"), Transport(protocol_version=LATEST_VERSION)),
        (modern("server/discover"), None),
        (modern("server/discover"), Transport(method="server/discover")),
    ],
)
def test_discover_may_arrive_bare_or_with_only_some_headers(server, message, transport):
    reply = run(message, server, transport)
    assert reply.status == 200
    assert reply.body["result"]["supportedVersions"][0] == LATEST_VERSION


def test_discover_still_refuses_headers_that_contradict_it(server):
    reply = run(modern("server/discover"), server, Transport(protocol_version="2025-11-25"))
    assert reply.status == 400 and error_of(reply)["code"] == HEADER_MISMATCH
    reply = run(modern("server/discover"), server, Transport(method="tools/list"))
    assert reply.status == 400 and error_of(reply)["code"] == HEADER_MISMATCH


def test_an_unsupported_version_in_the_meta_is_32022_listing_what_we_speak(server):
    message = modern("tools/list", meta={PV: "1900-01-01", CAPS: {}})
    # A header naming a version we do not speak is refused before the body is read further...
    reply = run(message, server, headers("tools/list", version="1900-01-01"))
    assert reply.status == 400 and error_of(reply)["code"] == UNSUPPORTED_PROTOCOL_VERSION
    # ...and so is a body that names one under a header that is fine.
    reply = run(message, server, headers("tools/list"))
    assert reply.status == 400 and error_of(reply)["code"] == UNSUPPORTED_PROTOCOL_VERSION
    assert error_of(reply)["data"]["requested"] == "1900-01-01"


LEGACY_REVISIONS = ["2025-11-25", "2025-06-18", "2025-03-26"]


@pytest.mark.parametrize("version", LEGACY_REVISIONS)
@pytest.mark.parametrize("method", ["tools/list", "tools/call", "server/discover"])
def test_a_handshake_revision_in_the_meta_is_refused_not_served_in_either_shape(
    server, version, method
):
    """Per-request `_meta` is how 2026-07-28 describes a request; the legacy revisions are opened
    with `initialize`. A request that names one of them in `_meta` is a version the endpoint does
    not speak that way, so it is -32022 (HTTP 400) and nothing is run, never a modern-shaped
    answer."""
    extra = {"name": "echo"} if method == "tools/call" else {}
    message = modern(method, meta={PV: version, CAPS: {}}, **extra)
    for transport in (
        headers(method, extra.get("name"), version=version),  # header and body agree on the old one
        headers(method, extra.get("name")),  # header says modern, body says old
        Transport(),  # no headers at all
    ):
        reply = run(message, server, transport)
        assert reply.status == 400
        assert reply.body["id"] == 1 and "result" not in reply.body
        error = error_of(reply)
        assert error["code"] == UNSUPPORTED_PROTOCOL_VERSION
        assert error["data"] == {"supported": list(SUPPORTED_VERSIONS), "requested": version}
        assert "initialize" in error["message"] and LATEST_VERSION in error["message"]
    assert server.calls == []


@pytest.mark.parametrize("version", LEGACY_REVISIONS)
def test_a_handshake_revision_in_the_meta_is_checked_before_the_headers_are_compared(
    server, version
):
    """The body names a version the endpoint refuses, so that is what the client is told, whether
    or not the headers also disagree (the version header's own refusal comes first, as above)."""
    message = modern("tools/list", meta={PV: version, CAPS: {}})
    reply = run(message, server, Transport(protocol_version=LATEST_VERSION, method="other"))
    assert error_of(reply)["code"] == UNSUPPORTED_PROTOCOL_VERSION
    # whereas a modern body under an old header is still a header mismatch
    reply = run(modern("tools/list"), server, headers("tools/list", version=version))
    assert error_of(reply)["code"] == HEADER_MISMATCH


@pytest.mark.parametrize("version", LEGACY_REVISIONS)
def test_a_handshake_revision_in_the_meta_does_not_need_the_capabilities_to_be_refused(
    server, version
):
    reply = run(modern("tools/list", meta={PV: version}), server, headers("tools/list"))
    assert reply.status == 400 and error_of(reply)["code"] == UNSUPPORTED_PROTOCOL_VERSION


def test_a_handshake_revision_in_the_meta_of_a_batch_message_is_refused_in_the_array(server):
    """A batch always travels in a 200; the refusal is that message's own element, and the other
    messages are answered in their own shape."""
    old = modern("tools/list", 2, meta={PV: "2025-11-25", CAPS: {}})
    # Under the modern header: a good modern message, a refused one, one with no _meta at all.
    batch = [modern("tools/list", 1), old, legacy("tools/list", 3)]
    reply = run(batch, server, headers(version=LATEST_VERSION))
    assert reply.status == 200
    first, second, third = reply.body
    assert first["result"]["resultType"] == "complete"
    assert second["id"] == 2 and second["error"]["code"] == UNSUPPORTED_PROTOCOL_VERSION
    assert second["error"]["data"]["requested"] == "2025-11-25"
    assert third["error"]["code"] == INVALID_PARAMS  # a different complaint: no _meta at all
    # Under an old header: the legacy message is served plain, the one that names a version in
    # _meta is refused, and a modern one is a header mismatch.
    reply = run(
        [legacy("tools/list", 1), old, modern("tools/list", 3)],
        server,
        headers(version="2025-11-25"),
    )
    assert reply.status == 200
    assert reply.body[0]["result"] == {"tools": [ECHO_TOOL]}
    assert reply.body[1]["error"]["code"] == UNSUPPORTED_PROTOCOL_VERSION
    assert reply.body[2]["error"]["code"] == HEADER_MISMATCH


def test_only_the_modern_revision_may_be_named_in_the_meta(server):
    assert sorted(protocol.MODERN_VERSIONS) == [LATEST_VERSION]
    ok = run(modern("tools/list"), server, headers("tools/list"))
    assert ok.status == 200 and ok.body["result"]["resultType"] == "complete"


@pytest.mark.parametrize(
    "meta",
    [
        {PV: LATEST_VERSION},  # capabilities missing
        {PV: LATEST_VERSION, CAPS: "none"},
        {PV: LATEST_VERSION, CAPS: None},
        {PV: 20260728, CAPS: {}},
        {PV: ["2026-07-28"], CAPS: {}},
    ],
)
def test_the_required_meta_fields_are_enforced_with_a_400(server, meta):
    reply = run(modern("tools/list", meta=meta), server, headers("tools/list"))
    assert reply.status == 400
    assert error_of(reply)["code"] == INVALID_PARAMS
    assert server.calls == []


def test_a_meta_that_is_not_an_object_is_invalid_params(server):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": "x"}}
    assert error_of(run(message, server))["code"] == INVALID_PARAMS


# A request that is plainly modern but has a malformed `_meta` is -32602 with HTTP 400, as the
# specification says of a request missing a required field. "Plainly modern" is the protocol
# version key in `_meta` (whatever it holds), the modern MCP-Protocol-Version header, or
# `server/discover`, which only exists in the modern revision.
MALFORMED_META = [
    pytest.param("x", id="meta-a-string"),
    pytest.param(5, id="meta-a-number"),
    pytest.param(["a"], id="meta-a-list"),
    pytest.param(True, id="meta-true"),
    pytest.param(False, id="meta-false"),
    pytest.param(0, id="meta-zero"),
    pytest.param("", id="meta-empty-string"),
]
MALFORMED_MODERN_META = [
    pytest.param({PV: LATEST_VERSION}, id="capabilities-missing"),
    pytest.param({PV: LATEST_VERSION, CAPS: "none"}, id="capabilities-a-string"),
    pytest.param({PV: LATEST_VERSION, CAPS: None}, id="capabilities-null"),
    pytest.param({PV: LATEST_VERSION, CAPS: []}, id="capabilities-a-list"),
    pytest.param({PV: LATEST_VERSION, CAPS: 0}, id="capabilities-zero"),
    pytest.param({PV: None, CAPS: {}}, id="version-null"),
    pytest.param({PV: 20260728, CAPS: {}}, id="version-a-number"),
    pytest.param({PV: ["2026-07-28"], CAPS: {}}, id="version-a-list"),
    pytest.param({PV: {}, CAPS: {}}, id="version-an-object"),
    pytest.param({PV: True, CAPS: {}}, id="version-true"),
    pytest.param({CAPS: {}}, id="version-missing"),
    pytest.param({}, id="nothing"),
]


def _assert_malformed_modern(reply, server):
    assert reply.status == 400
    assert error_of(reply)["code"] == INVALID_PARAMS
    assert reply.body["id"] == 1 and "result" not in reply.body
    assert server.calls == []


@pytest.mark.parametrize("meta", MALFORMED_META)
@pytest.mark.parametrize("method", ["tools/list", "tools/call", "server/discover"])
def test_a_meta_that_is_not_an_object_is_a_400_under_the_modern_header(server, meta, method):
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": {"name": "echo", "_meta": meta},
    }
    transport = headers(method, "echo")
    _assert_malformed_modern(run(message, server, transport), server)


@pytest.mark.parametrize("meta", MALFORMED_META)
def test_discover_is_modern_so_a_meta_that_is_not_an_object_is_a_400_even_with_no_headers(
    server, meta
):
    message = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}}
    for transport in (None, Transport(protocol_version="2025-11-25")):
        _assert_malformed_modern(run(message, server, transport), server)


@pytest.mark.parametrize("meta", MALFORMED_META)
def test_a_meta_that_is_not_an_object_stays_a_legacy_200_when_nothing_says_modern(server, meta):
    """Legacy errors travel in a 200 (a legacy request's `_meta` is not required, so nothing makes
    this request modern); it is still -32602, never a result."""
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": meta}}
    for transport in (None, Transport(protocol_version="2025-11-25")):
        reply = run(message, server, transport)
        assert reply.status == 200 and error_of(reply)["code"] == INVALID_PARAMS


PARAMS_NOT_AN_OBJECT = ["x", 5, ["a"], True, False, 0, ""]


@pytest.mark.parametrize("params", PARAMS_NOT_AN_OBJECT)
@pytest.mark.parametrize("method", ["tools/list", "tools/call", "server/discover"])
def test_params_that_are_not_an_object_are_a_400_under_the_modern_header(server, params, method):
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    _assert_malformed_modern(run(message, server, headers(method, "echo")), server)


@pytest.mark.parametrize("params", PARAMS_NOT_AN_OBJECT)
@pytest.mark.parametrize("transport", [None, Transport(protocol_version="2025-11-25")])
def test_params_that_are_not_an_object_stay_a_legacy_200_when_nothing_says_modern(
    server, params, transport
):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": params}
    reply = run(message, server, transport)
    assert reply.status == 200 and error_of(reply)["code"] == INVALID_PARAMS


@pytest.mark.parametrize("meta", MALFORMED_MODERN_META)
@pytest.mark.parametrize("method", ["tools/list", "tools/call"])
def test_every_malformed_modern_meta_is_a_400_under_the_modern_header(server, meta, method):
    extra = {"name": "echo"} if method == "tools/call" else {}
    message = modern(method, meta=meta, **extra)
    _assert_malformed_modern(run(message, server, headers(method, extra.get("name"))), server)


@pytest.mark.parametrize(
    "meta",
    [
        pytest.param({PV: None, CAPS: {}}, id="version-null"),
        pytest.param({PV: 20260728, CAPS: {}}, id="version-a-number"),
        pytest.param({PV: ["2026-07-28"], CAPS: {}}, id="version-a-list"),
        pytest.param({PV: LATEST_VERSION}, id="capabilities-missing"),
        pytest.param({PV: LATEST_VERSION, CAPS: "none"}, id="capabilities-a-string"),
    ],
)
def test_a_meta_with_the_version_key_is_modern_even_with_no_headers_at_all(server, meta):
    """The key makes the request modern, whatever it holds. A `null` version used to read as "no
    version" and the request was served as a legacy one, in a 200."""
    _assert_malformed_modern(run(modern("tools/list", meta=meta), server, Transport()), server)


def test_a_null_version_with_good_capabilities_is_not_served_as_legacy(server):
    message = modern("tools/list", meta={PV: None, CAPS: {}})
    for transport in (None, Transport(), Transport(protocol_version="2025-11-25")):
        reply = run(message, server, transport)
        assert reply.status == 400 and error_of(reply)["code"] == INVALID_PARAMS
        assert "result" not in reply.body


@pytest.mark.parametrize(
    "meta",
    [
        pytest.param({PV: LATEST_VERSION, CAPS: "none"}, id="capabilities-a-string"),
        pytest.param({PV: LATEST_VERSION, CAPS: None}, id="capabilities-null"),
        pytest.param({PV: LATEST_VERSION, CAPS: []}, id="capabilities-a-list"),
        pytest.param({PV: None}, id="version-null"),
        pytest.param({PV: 7}, id="version-a-number"),
    ],
)
def test_discover_may_leave_the_capabilities_out_but_not_send_them_wrong(server, meta):
    reply = run(modern("server/discover", meta=meta), server)
    _assert_malformed_modern(reply, server)
    # left out altogether it is fine, as before
    bare = run(modern("server/discover", meta={PV: LATEST_VERSION}), server)
    assert bare.status == 200


@pytest.mark.parametrize(
    "meta",
    [
        pytest.param("x", id="meta-a-string"),
        pytest.param({PV: None, CAPS: {}}, id="version-null"),
        pytest.param({PV: LATEST_VERSION}, id="capabilities-missing"),
        pytest.param({PV: LATEST_VERSION, CAPS: "none"}, id="capabilities-a-string"),
        pytest.param({PV: ["x"], CAPS: {}}, id="version-a-list"),
    ],
)
def test_in_a_batch_a_malformed_modern_message_is_an_invalid_params_element_in_a_200(server, meta):
    """A message inside a batch always travels in a 200, so its error is its own array element: it
    must still be -32602, carry that message's id, and not stop the good messages around it."""
    bad = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": meta}}
    good = modern("tools/list", 1)
    for transport in (headers(version=LATEST_VERSION), Transport()):
        reply = run([good, bad, good | {"id": 3}], server, transport)
        assert reply.status == 200
        first, second, third = reply.body
        if transport.protocol_version:
            assert first["result"]["resultType"] == "complete"
            assert third["result"]["resultType"] == "complete"
        assert second["id"] == 2
        assert second["error"]["code"] == INVALID_PARAMS and "result" not in second
    assert server.calls == []


def test_a_batch_of_malformed_params_is_answered_element_by_element(server):
    batch = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": "x"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": ["x"]},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": 5}},
    ]
    reply = run(batch, server, headers(version=LATEST_VERSION))
    assert reply.status == 200
    assert [r["id"] for r in reply.body] == [1, 2, 3]
    assert [r["error"]["code"] for r in reply.body] == [INVALID_PARAMS] * 3


def test_a_notification_with_a_malformed_meta_is_still_accepted_without_a_body(server):
    """Header and `_meta` rules are for requests; the spec defines none for notifications."""
    notification = {"jsonrpc": "2.0", "method": "notifications/x", "params": {"_meta": "x"}}
    assert run(notification, server, headers(version=LATEST_VERSION)).status == 202


def test_client_info_and_unknown_meta_keys_are_accepted(server):
    meta = {
        PV: LATEST_VERSION,
        CAPS: {"extensions": {"io.modelcontextprotocol/ui": {}}},
        "io.modelcontextprotocol/clientInfo": {"name": "c", "version": "1"},
        "traceparent": "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01",
        "progressToken": "p",
    }
    assert run(modern("tools/list", meta=meta), server, headers("tools/list")).status == 200


# --- Modern: the headers must say what the body says -------------------------------------------
@pytest.mark.parametrize(
    ("transport", "words"),
    [
        (Transport(), "MCP-Protocol-Version header is required"),
        (Transport(protocol_version="2025-11-25", method="tools/list"), "MCP-Protocol-Version"),
        (Transport(protocol_version=LATEST_VERSION), "Mcp-Method header is required"),
        (Transport(protocol_version=LATEST_VERSION, method="tools/call"), "Mcp-Method header says"),
    ],
)
def test_modern_headers_that_are_missing_or_wrong_are_a_32020_400(server, transport, words):
    reply = run(modern("tools/list"), server, transport)
    assert reply.status == 400
    assert error_of(reply)["code"] == HEADER_MISMATCH
    assert words in error_of(reply)["message"]
    assert reply.body["id"] == 1
    assert server.calls == []


def test_tools_call_needs_an_mcp_name_that_matches_the_tool(server):
    call = modern("tools/call", name="echo")
    missing = run(call, server, headers("tools/call"))
    assert missing.status == 400 and "Mcp-Name header is required" in error_of(missing)["message"]
    wrong = run(call, server, headers("tools/call", "other"))
    assert wrong.status == 400 and error_of(wrong)["code"] == HEADER_MISMATCH
    assert server.calls == []
    assert run(call, server, headers("tools/call", "echo")).status == 200


def _sentinel(text):
    return "=?base64?" + base64.b64encode(text.encode()).decode() + "?="


@pytest.mark.parametrize("name", ["échos", "tool name with spaces", "=?base64?x?=", " padded "])
def test_an_mcp_name_in_the_base64_sentinel_form_is_decoded_before_comparing(server, name):
    call = modern("tools/call", name=name)
    assert run(call, server, headers("tools/call", _sentinel(name))).status == 200
    # ...and the plain spelling of a name that needed encoding is not what the body says
    assert run(call, server, headers("tools/call", _sentinel(name + "x"))).status == 400


@pytest.mark.parametrize(
    "value", ["=?base64?!!!not base64!!!?=", "=?base64?/w==?="]
)  # bad, not UTF-8
def test_a_malformed_sentinel_is_a_header_mismatch(server, value):
    reply = run(modern("tools/call", name="echo"), server, headers("tools/call", value))
    assert reply.status == 400 and error_of(reply)["code"] == HEADER_MISMATCH


def test_a_plain_mcp_name_that_merely_looks_like_the_sentinel_is_compared_as_text(server):
    call = modern("tools/call", name="=?base64?ZWNobw==?=x")  # prefix but not the suffix
    assert run(call, server, headers("tools/call", "=?base64?ZWNobw==?=x")).status == 200


def test_a_batch_is_held_to_the_version_header_but_not_to_one_method_header(server):
    messages = [modern("tools/list", 1), modern("tools/call", 2, name="echo")]
    # Mcp-Method cannot name two methods, so it is not compared (here it is even absent).
    reply = run(messages, server, Transport(protocol_version=LATEST_VERSION))
    assert reply.status == 200 and [r["id"] for r in reply.body] == [1, 2]
    assert all("result" in r for r in reply.body)
    # ...but the protocol version header must still agree with each message
    for transport in (Transport(protocol_version="2025-11-25"), Transport()):
        mismatch = run(messages, server, transport)
        assert [r["error"]["code"] for r in mismatch.body] == [HEADER_MISMATCH, HEADER_MISMATCH]


# --- tools/list and tools/call parameters -------------------------------------------------------
@pytest.mark.parametrize("cursor", ["abc", "1", 5, {"a": 1}])
def test_tools_list_has_no_pages_so_a_cursor_is_invalid(server, cursor):
    reply = run(legacy("tools/list", cursor=cursor), server)
    assert error_of(reply)["code"] == INVALID_PARAMS


@pytest.mark.parametrize("cursor", [None, ""])
def test_an_empty_cursor_is_the_first_page(server, cursor):
    assert run(legacy("tools/list", cursor=cursor), server).status == 200


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"name": ""},
        {"name": 5},
        {"name": ["echo"]},
        {"name": "echo", "arguments": "x"},
        {"name": "echo", "arguments": [1]},
    ],
)
def test_tools_call_validates_its_own_parameters(server, params):
    reply = run(legacy("tools/call", **params), server)
    assert error_of(reply)["code"] == INVALID_PARAMS
    assert server.calls == []


def test_missing_arguments_are_an_empty_object(server):
    run(legacy("tools/call", name="echo"), server)
    run(legacy("tools/call", name="echo", arguments=None), server)
    assert server.calls == [("echo", {}), ("echo", {})]


def test_a_protocol_error_from_the_application_is_passed_on(server):
    reply = run(legacy("tools/call", 4, name="missing"), server)
    assert reply.status == 200
    assert reply.body == {
        "jsonrpc": "2.0",
        "id": 4,
        "error": {"code": INVALID_PARAMS, "message": "Unknown tool: missing"},
    }


# --- Arguments that fail the schema: a result or a JSON-RPC error, by revision -------------------
# 2025-11-25 and 2026-07-28 make input validation a tool execution error, so the model sees the
# complaint and corrects itself; 2025-06-18 and 2025-03-26 call it a protocol error.
def test_bad_arguments_are_an_error_result_in_the_modern_revision(server):
    reply = run(modern("tools/call", 6, name="picky"), server, headers("tools/call", "picky"))
    assert reply.status == 200
    result = reply.body["result"]
    assert reply.body["id"] == 6 and "error" not in reply.body
    assert result["isError"] is True
    assert result["content"] == BAD_ARGUMENTS_RESULT["content"]
    assert result["resultType"] == "complete"  # decorated like any other modern result
    assert result["_meta"] == {protocol.META_SERVER_INFO: SERVER_INFO}


def test_bad_arguments_are_an_error_result_in_revision_2025_11_25(server):
    reply = run(legacy("tools/call", 6, name="picky"), server, headers(version="2025-11-25"))
    assert reply.status == 200
    assert reply.body == {"jsonrpc": "2.0", "id": 6, "result": BAD_ARGUMENTS_RESULT}


@pytest.mark.parametrize("version", ["2025-06-18", "2025-03-26"])
def test_bad_arguments_are_invalid_params_before_revision_2025_11_25(server, version):
    reply = run(legacy("tools/call", 6, name="picky"), server, headers(version=version))
    assert reply.status == 200
    assert reply.body == {
        "jsonrpc": "2.0",
        "id": 6,
        "error": {"code": INVALID_PARAMS, "message": BAD_ARGUMENTS_TEXT},
    }


def test_bad_arguments_without_a_version_header_are_taken_as_the_oldest_revision(server):
    reply = run(legacy("tools/call", 6, name="picky"), server)  # no MCP-Protocol-Version header
    assert error_of(reply) == {"code": INVALID_PARAMS, "message": BAD_ARGUMENTS_TEXT}


def test_a_malformed_tools_call_is_invalid_params_in_every_revision(server):
    for version in SUPPORTED_VERSIONS:
        message = (
            modern("tools/call", name="echo", arguments=[1])
            if version == LATEST_VERSION
            else legacy("tools/call", name="echo", arguments=[1])
        )
        reply = run(message, server, headers("tools/call", "echo", version=version))
        assert error_of(reply)["code"] == INVALID_PARAMS, version
    assert server.calls == []


# --- Internal errors ---------------------------------------------------------------------------
def test_an_unexpected_exception_is_32603_with_no_detail_and_is_reported(server):
    seen = []
    reply = run(
        legacy("tools/call", 5, name="boom"),
        server,
        report_error=lambda exc, method: seen.append((exc, method)),
    )
    assert reply.status == 500
    assert reply.body == {
        "jsonrpc": "2.0",
        "id": 5,
        "error": {"code": INTERNAL_ERROR, "message": "Internal error."},
    }
    assert "secret" not in json.dumps(reply.body)
    assert [(type(exc), method) for exc, method in seen] == [(RuntimeError, "tools/call")]


def test_an_internal_error_without_a_reporter_is_still_safe(server):
    assert run(legacy("tools/call", name="boom"), server).status == 500


# --- Batches -----------------------------------------------------------------------------------
def test_a_batch_is_answered_with_a_list_in_order_leaving_out_notifications(server):
    batch = [
        legacy("ping", 1),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        legacy("tools/list", "two"),
    ]
    reply = run(batch, server)
    assert reply.status == 200
    assert reply.body == [
        {"jsonrpc": "2.0", "id": 1, "result": {}},
        {"jsonrpc": "2.0", "id": "two", "result": {"tools": [ECHO_TOOL]}},
    ]


def test_a_batch_of_only_notifications_gets_no_body(server):
    batch = [{"jsonrpc": "2.0", "method": "notifications/initialized"}] * 3
    assert run(batch, server) == protocol.Reply(202, None)


def test_one_bad_message_does_not_spoil_the_rest_of_a_batch(server):
    batch = [legacy("ping", 1), "junk", legacy("tools/call", 3, name="boom"), legacy("nope", 4)]
    reply = run(batch, server)
    assert reply.status == 200  # per-message errors travel inside the 200
    codes = [r.get("error", {}).get("code") for r in reply.body]
    assert codes == [None, INVALID_REQUEST, INTERNAL_ERROR, METHOD_NOT_FOUND]
    assert reply.body[0]["result"] == {}


def test_an_empty_batch_is_invalid(server):
    reply = run([], server)
    assert reply.status == 400 and error_of(reply)["code"] == INVALID_REQUEST


def test_a_batch_may_hold_twenty_messages_but_not_twenty_one(server):
    assert MAX_BATCH == 20
    ok = run([legacy("ping", n) for n in range(20)], server)
    assert ok.status == 200 and len(ok.body) == 20
    too_many = run([legacy("ping", n) for n in range(21)], server)
    assert too_many.status == 400 and error_of(too_many)["code"] == INVALID_REQUEST
    assert "20" in error_of(too_many)["message"]


def test_a_modern_error_inside_a_batch_has_no_http_status_of_its_own(server):
    reply = run([modern("ping", 1)], server, Transport(protocol_version=LATEST_VERSION))
    assert reply.status == 200
    assert reply.body[0]["error"]["code"] == METHOD_NOT_FOUND
