"""JSON-RPC 2.0 and the envelope of the Model Context Protocol, with no web framework in it.

This module knows the wire format and nothing else: it takes the parsed body of one POST, the three
HTTP headers MCP mirrors from it, and an object that answers the questions only the application can
(`Server`), and returns the status and body to send. It imports nothing from Django, so every rule
in it is unit tested directly (`tests/test_protocol.py`).

Two eras of the protocol are served from the one endpoint, statelessly:

* **Modern** (revision 2026-07-28). There is no handshake: every request carries its protocol
  version and the client's capabilities in `params._meta`, and the HTTP headers
  `MCP-Protocol-Version`, `Mcp-Method` and (for `tools/call`) `Mcp-Name` repeat what the body says,
  so that an intermediary and the server can never disagree about it. Results carry `resultType`,
  the server's identity in `_meta`, and for the list and discover results `ttlMs` and `cacheScope`.
* **Legacy** (2025-03-26, 2025-06-18, 2025-11-25). A client opens with `initialize`, we answer with
  the version both sides speak, and its later requests carry only the `MCP-Protocol-Version` header.
  There is no session: nothing is remembered between requests, so a legacy client that skips
  `initialize` is simply served. Legacy results are the plain shapes those revisions define.

A request that carries the `io.modelcontextprotocol/protocolVersion` key in `_meta` is modern; any
other is legacy, at the version in the header (2025-03-26 when there is none, as that revision
allows). The version a modern request names in `_meta` must be a modern one (2026-07-28): naming a
legacy revision there is refused with `-32022` (see `_handshake_version_in_meta`), never served in
either shape. `server/discover` is the one method that may arrive bare, because it is how a client
learns what we speak.
"""

import base64
import binascii
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

JSONRPC_VERSION = "2.0"

LATEST_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SUPPORTED_VERSIONS = (LATEST_VERSION, *LEGACY_VERSIONS)
# Versions whose requests describe themselves in `_meta` (no `initialize` handshake).
MODERN_VERSIONS = frozenset({LATEST_VERSION})
# What a request with no `MCP-Protocol-Version` header is taken to speak (2025-06-18 allows this).
ASSUMED_LEGACY_VERSION = "2025-03-26"
# From this revision on, arguments that fail a tool's input schema are a tool execution error (an
# `isError` result) rather than a JSON-RPC error. Versions are ISO dates, so they compare as text.
ARGUMENT_ERRORS_ARE_RESULTS_FROM = "2025-11-25"

MAX_BATCH = 20

# JSON-RPC 2.0's own codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# The codes revision 2026-07-28 allocates (-32021, a missing client capability, is never needed:
# no tool here asks anything of the client).
HEADER_MISMATCH = -32020
UNSUPPORTED_PROTOCOL_VERSION = -32022

META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

# What we offer. Tools only, and the list never changes under a client's feet, so no `listChanged`.
CAPABILITIES: dict[str, Any] = {"tools": {"listChanged": False}}

# Caching hints on results that are cacheable in the modern revision. What `server/discover` says
# is the same for everybody; the tool list depends on the key presented (its scope and its owner's
# role), so it is private to that key, and short-lived because a role can be edited at any time.
DISCOVER_TTL_MS = 300_000
DISCOVER_CACHE_SCOPE = "public"
TOOLS_LIST_TTL_MS = 60_000
TOOLS_LIST_CACHE_SCOPE = "private"
TOOLS_LIST_CACHE = (TOOLS_LIST_TTL_MS, TOOLS_LIST_CACHE_SCOPE)

_NAME_HEADER_PREFIX = "=?base64?"
_NAME_HEADER_SUFFIX = "?="
_ECHO_LIMIT = 100  # how much of a client-supplied string is repeated back in an error message


class ProtocolError(Exception):
    """A JSON-RPC error to send back. `http_status` is the HTTP status to use when it answers a
    single message (a message inside a batch always travels in a 200 response)."""

    def __init__(
        self, code: int, message: str, data: Any = None, http_status: int | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.http_status = http_status


class InvalidArguments(ProtocolError):
    """The arguments of a `tools/call` do not match the tool's input schema.

    What that is on the wire depends on the revision the client speaks. Revisions 2025-06-18 and
    earlier call it a protocol error (`-32602`). From 2025-11-25 on, input validation is a *tool
    execution error*: an ordinary result with `isError: true`, so that the model reads the complaint
    and corrects itself, which a JSON-RPC error would hide from it. The server raises this with the
    result for the second case in `result`, and `_tools_call` picks the form that fits the era."""

    def __init__(self, message: str, result: dict[str, Any]) -> None:
        super().__init__(INVALID_PARAMS, message)
        self.result = result


class Server(Protocol):
    """What the application supplies. Each method may raise `ProtocolError` for a request it
    cannot make sense of (`call_tool` raises `InvalidArguments` for arguments that fail the tool's
    schema); anything else it raises is reported and answered as an internal error."""

    def server_info(self) -> dict[str, Any]: ...

    def instructions(self) -> str: ...

    def list_tools(self) -> list[dict[str, Any]]: ...

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Transport:
    """The HTTP headers that mirror the body. Plain strings, or None when the header is absent."""

    protocol_version: str | None = None  # MCP-Protocol-Version
    method: str | None = None  # Mcp-Method
    name: str | None = None  # Mcp-Name, possibly in the `=?base64?...?=` form


@dataclass(frozen=True)
class Reply:
    """What to send: the HTTP status and the JSON body (None means no body, as for a 202)."""

    status: int
    body: Any = None


@dataclass(frozen=True)
class Era:
    version: str
    modern: bool


ReportError = Callable[[BaseException, str | None], None]


# --- Building and reading JSON ------------------------------------------------------------------
def _reject_constant(name: str) -> Any:
    raise ValueError(name)  # NaN and Infinity are not JSON


def parse(raw: bytes | str) -> Any:
    """The JSON value in a request body, or a `-32700` error (HTTP 400). The reason is never
    echoed: a parser's message can quote the body."""
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        return json.loads(text, parse_constant=_reject_constant)
    # A value nested thousands deep raises RecursionError, which is not a ValueError.
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ProtocolError(
            PARSE_ERROR, "The request body is not valid JSON.", http_status=400
        ) from None


def error_body(request_id: Any, exc: ProtocolError) -> dict[str, Any]:
    error: dict[str, Any] = {"code": exc.code, "message": exc.message}
    if exc.data is not None:
        error["data"] = exc.data
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}


def _result_body(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def _echo(value: Any) -> str:
    text = value if isinstance(value, str) else repr(value)
    return text[:_ECHO_LIMIT]


def _usable_id(value: Any) -> bool:
    # MCP forbids a null id, and a bool is an int to Python but not to JSON.
    return isinstance(value, str | int) and not isinstance(value, bool)


def _id_of(message: Any) -> Any:
    """The id to put on an error for `message`: its own if it has a usable one, else null."""
    if isinstance(message, dict) and _usable_id(message.get("id")):
        return message["id"]
    return None


# --- Errors that more than one place raises -----------------------------------------------------
def _invalid_params(message: str, *, http_status: int | None = None) -> ProtocolError:
    return ProtocolError(INVALID_PARAMS, message, http_status=http_status)


def _unsupported_version(requested: Any, *, message: str | None = None) -> ProtocolError:
    return ProtocolError(
        UNSUPPORTED_PROTOCOL_VERSION,
        message or "Unsupported protocol version",
        {"supported": list(SUPPORTED_VERSIONS), "requested": _echo(requested)},
        http_status=400,
    )


def _handshake_version_in_meta(requested: str) -> ProtocolError:
    """A handshake-era revision named in `params._meta`.

    The per-request `_meta` is how revision 2026-07-28 and later describe a request, and the
    specification calls 2025-11-25 and earlier "legacy" because they are opened with `initialize`
    instead. A revision that has no per-request metadata cannot be requested through it, and
    answering such a request in either shape would be a guess: the modern shape is not what that
    revision's client expects, and the legacy shape is not what a request that carries modern
    metadata is entitled to. So it is refused as an unsupported version, which is what the
    specification prescribes for a requested version the server does not implement. `supported`
    still lists every revision we speak (the legacy ones through `initialize`), as the
    specification's own example does."""
    return _unsupported_version(
        requested,
        message=(
            f"Unsupported protocol version: {_echo(requested)} is opened with initialize and "
            f"sends no per-request _meta. Use {LATEST_VERSION} here, or initialize."
        ),
    )


def _header_mismatch(detail: str) -> ProtocolError:
    return ProtocolError(HEADER_MISMATCH, f"Header mismatch: {detail}", http_status=400)


# --- Entry point --------------------------------------------------------------------------------
def handle(
    payload: Any,
    server: Server,
    transport: Transport | None = None,
    *,
    report_error: ReportError | None = None,
) -> Reply:
    """Answer one POST: `payload` is its parsed body, a message or a batch (list) of messages."""
    transport = transport or Transport()
    version = transport.protocol_version
    if version is not None and version not in SUPPORTED_VERSIONS:
        # Whatever the body says, a version we do not speak is refused before it is read further.
        return _refuse(_id_of(payload), _unsupported_version(version))

    if isinstance(payload, list):
        return _handle_batch(payload, server, transport, report_error)

    response, status = _handle_message(payload, server, transport, report_error, single=True)
    return Reply(status, response)


def _refuse(request_id: Any, exc: ProtocolError) -> Reply:
    return Reply(exc.http_status or 200, error_body(request_id, exc))


def _handle_batch(
    payload: list, server: Server, transport: Transport, report_error: ReportError | None
) -> Reply:
    if not payload:
        return _refuse(None, ProtocolError(INVALID_REQUEST, "A batch cannot be empty.", None, 400))
    if len(payload) > MAX_BATCH:
        return _refuse(
            None,
            ProtocolError(
                INVALID_REQUEST, f"Send at most {MAX_BATCH} messages in one batch.", None, 400
            ),
        )
    responses = []
    for message in payload:
        response, _status = _handle_message(message, server, transport, report_error, single=False)
        if response is not None:
            responses.append(response)
    # Notifications and client responses have no answer; a batch of nothing else gets no body.
    return Reply(200, responses) if responses else Reply(202)


def _handle_message(
    message: Any,
    server: Server,
    transport: Transport,
    report_error: ReportError | None,
    *,
    single: bool,
) -> tuple[dict[str, Any] | None, int]:
    """The response to one message (None when it needs none) and the status for it alone."""
    request_id = _id_of(message)
    method: str | None = None
    try:
        if not _is_request(message):
            return None, 202
        method = message["method"]
        result = _route(message, server, transport, single=single)
        return _result_body(request_id, result), 200
    except ProtocolError as exc:
        return error_body(request_id, exc), exc.http_status or 200
    except Exception as exc:  # nothing a handler raises may escape as a stack trace
        if report_error is not None:
            report_error(exc, method)
        # No detail: the message of an unexpected exception can name tables, paths or values.
        error = ProtocolError(INTERNAL_ERROR, "Internal error.", http_status=500)
        return error_body(request_id, error), 500


def _is_request(message: Any) -> bool:
    """True for a request, False for a notification or a client's response; invalid JSON-RPC
    raises. (A response from the client answers a request we never sent, so it is only accepted.)"""
    if not isinstance(message, dict):
        raise ProtocolError(INVALID_REQUEST, "Each message must be a JSON object.", None, 400)
    if message.get("jsonrpc") != JSONRPC_VERSION:
        raise ProtocolError(INVALID_REQUEST, 'The "jsonrpc" member must be "2.0".', None, 400)
    if "method" in message:
        method = message["method"]
        if not isinstance(method, str) or not method:
            raise ProtocolError(INVALID_REQUEST, 'The "method" must be a string.', None, 400)
        if "id" not in message:
            return False  # a notification
        if not _usable_id(message["id"]):
            raise ProtocolError(
                INVALID_REQUEST, 'The "id" must be a string or a number.', None, 400
            )
        return True
    if "id" in message and ("result" in message or "error" in message):
        return False  # a response to something the client believes we asked
    raise ProtocolError(INVALID_REQUEST, "That is not a JSON-RPC request.", None, 400)


# --- Routing ------------------------------------------------------------------------------------
def _route(
    message: dict[str, Any], server: Server, transport: Transport, *, single: bool
) -> dict[str, Any]:
    method: str = message["method"]
    params = message.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        # Without params there is no `_meta`, so a request that is plainly modern is missing the
        # required fields, which is a 400.
        raise _invalid_params(
            "The params must be an object.",
            http_status=400 if _claims_modern(method, transport) else None,
        )

    era = _resolve_era(method, params, transport, single=single)
    not_found = ProtocolError(
        METHOD_NOT_FOUND,
        f"Method not found: {_echo(method)}",
        # Modern servers answer an unknown method with a 404 so that it cannot be mistaken for an
        # old server that is not an MCP endpoint at all; the body tells the two apart.
        http_status=404 if era.modern and single else None,
    )

    if method == "server/discover":
        return _discover(server)
    if method == "tools/list":
        return _decorate(_tools_list(server, params), era, server, TOOLS_LIST_CACHE)
    if method == "tools/call":
        return _decorate(_tools_call(server, params, era), era, server)
    if era.modern:
        # `initialize` and `ping` belong to the handshake eras; the modern revision removed both.
        raise not_found
    if method == "initialize":
        return _initialize(server, params)
    if method == "ping":
        return {}
    raise not_found


def _decorate(
    result: dict[str, Any],
    era: Era,
    server: Server,
    cache: tuple[int, str] | None = None,
) -> dict[str, Any]:
    """Add what the modern revision wants on every result; legacy results go out as they are."""
    if not era.modern:
        return result
    decorated: dict[str, Any] = {"resultType": "complete", **result}
    decorated["_meta"] = {**result.get("_meta", {}), META_SERVER_INFO: server.server_info()}
    if cache is not None:
        decorated["ttlMs"], decorated["cacheScope"] = cache
    return decorated


def _claims_modern(method: str, transport: Transport) -> bool:
    """True when a request says, outside its `_meta`, that it is in the modern revision: it carries
    the modern `MCP-Protocol-Version` header, or it is `server/discover`, which only exists there.
    (The other two modern headers mean nothing without the first, and legacy clients never send
    any of them.) A request like that is held to the modern rules whatever its `_meta` looks like,
    including when the `_meta` is so broken that it cannot be read for its own version."""
    return method == "server/discover" or transport.protocol_version in MODERN_VERSIONS


def _resolve_era(method: str, params: dict[str, Any], transport: Transport, *, single: bool) -> Era:
    """Work out which era a request speaks, or refuse it.

    Anything *modern* that is malformed is `-32602` with HTTP 400, as the specification requires of
    a request missing a required `_meta` field: a request is modern when its `_meta` has the
    protocol-version key (whatever its value, so `null` counts) or when `_claims_modern` says so.
    Only a request that is plainly legacy is answered with the legacy status (200) for a `_meta`
    that is not an object."""
    meta = params.get("_meta")
    if meta is not None and not isinstance(meta, dict):
        raise _invalid_params(
            "The _meta must be an object.",
            http_status=400 if _claims_modern(method, transport) else None,
        )
    meta = meta or {}
    declared = meta.get(META_PROTOCOL_VERSION)
    lenient = method == "server/discover"  # may arrive bare: it is how a client finds out

    # The key being there is what makes a request modern, not what it holds: `null` is a value of
    # the wrong type (refused below), not "no version".
    if META_PROTOCOL_VERSION not in meta:
        version = transport.protocol_version or ASSUMED_LEGACY_VERSION
        if lenient:
            _check_headers(method, params, transport, declared=None, single=single)
            return Era(LATEST_VERSION, modern=True)
        if version in MODERN_VERSIONS:
            raise _invalid_params(
                f"Protocol version {version} needs params._meta[{META_PROTOCOL_VERSION!r}] and "
                f"params._meta[{META_CLIENT_CAPABILITIES!r}] (an empty object if there are none).",
                http_status=400,
            )
        return Era(version, modern=False)

    if not isinstance(declared, str):
        raise _invalid_params(f"{META_PROTOCOL_VERSION} must be a string.", http_status=400)
    if declared in LEGACY_VERSIONS:
        raise _handshake_version_in_meta(declared)
    if declared not in MODERN_VERSIONS:
        raise _unsupported_version(declared)
    # Required, and an object, except that `server/discover` may leave it out (it may arrive bare);
    # even there, one that is sent as something else is malformed.
    capabilities = meta.get(META_CLIENT_CAPABILITIES)
    if not isinstance(capabilities, dict) and (not lenient or META_CLIENT_CAPABILITIES in meta):
        raise _invalid_params(
            f"params._meta[{META_CLIENT_CAPABILITIES!r}] is required and must be an object; "
            "send {} if you have no capabilities.",
            http_status=400,
        )
    _check_headers(method, params, transport, declared=declared, single=single)
    return Era(declared, modern=True)


def _decode_name_header(value: str) -> str:
    """Mcp-Name is sent as plain text unless it is not header-safe, when it is `=?base64?...?=`."""
    if value.startswith(_NAME_HEADER_PREFIX) and value.endswith(_NAME_HEADER_SUFFIX):
        encoded = value[len(_NAME_HEADER_PREFIX) : -len(_NAME_HEADER_SUFFIX)]
        try:
            return base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            raise _header_mismatch("the Mcp-Name header is not valid base64.") from None
    return value


def _check_headers(
    method: str,
    params: dict[str, Any],
    transport: Transport,
    *,
    declared: str | None,
    single: bool,
) -> None:
    """The modern revision's headers must say what the body says. `server/discover` may leave them
    out (declared is None, or the headers are absent), but if they are there they must agree.

    A batch cannot mirror several methods in one header, so only the version is compared for it."""
    lenient = method == "server/discover"
    header = transport.protocol_version
    if header is None:
        if not lenient:
            raise _header_mismatch("the MCP-Protocol-Version header is required.")
    elif declared is not None and header != declared:
        raise _header_mismatch(
            f"the MCP-Protocol-Version header says {_echo(header)!r} but the body says "
            f"{_echo(declared)!r}."
        )
    if not single:
        return

    if transport.method is None:
        if not lenient:
            raise _header_mismatch("the Mcp-Method header is required.")
    elif transport.method != method:
        raise _header_mismatch(
            f"the Mcp-Method header says {_echo(transport.method)!r} but the body says "
            f"{_echo(method)!r}."
        )

    name = params.get("name")
    if method == "tools/call" and isinstance(name, str):
        if transport.name is None:
            raise _header_mismatch("the Mcp-Name header is required for tools/call.")
        if _decode_name_header(transport.name) != name:
            raise _header_mismatch(
                f"the Mcp-Name header says {_echo(transport.name)!r} but the body says "
                f"{_echo(name)!r}."
            )


# --- Methods ------------------------------------------------------------------------------------
def _initialize(server: Server, params: dict[str, Any]) -> dict[str, Any]:
    requested = params.get("protocolVersion")
    if not isinstance(requested, str) or not requested:
        raise _invalid_params("initialize needs the protocolVersion the client speaks.")
    # The handshake only exists in the legacy revisions, so a client asking for a modern version
    # here is answered with the newest legacy one; it can disconnect, or carry on that way.
    negotiated = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
    return {
        "protocolVersion": negotiated,
        "capabilities": CAPABILITIES,
        "serverInfo": server.server_info(),
        "instructions": server.instructions(),
    }


def _discover(server: Server) -> dict[str, Any]:
    return {
        "resultType": "complete",
        "supportedVersions": list(SUPPORTED_VERSIONS),
        "capabilities": CAPABILITIES,
        "_meta": {META_SERVER_INFO: server.server_info()},
        "instructions": server.instructions(),
        "ttlMs": DISCOVER_TTL_MS,
        "cacheScope": DISCOVER_CACHE_SCOPE,
    }


def _tools_list(server: Server, params: dict[str, Any]) -> dict[str, Any]:
    if params.get("cursor") not in (None, ""):
        # The whole list is one page, so there is no cursor this server could have handed out.
        raise _invalid_params("Invalid cursor: this server does not paginate tools/list.")
    return {"tools": server.list_tools()}


def _tools_call(server: Server, params: dict[str, Any], era: Era) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise _invalid_params("tools/call needs the name of the tool.")
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        # Not even an object: the request itself is malformed, in every revision.
        raise _invalid_params("The arguments must be an object.")
    try:
        return server.call_tool(name, arguments)
    except InvalidArguments as exc:
        if era.version >= ARGUMENT_ERRORS_ARE_RESULTS_FROM:
            return exc.result
        raise
