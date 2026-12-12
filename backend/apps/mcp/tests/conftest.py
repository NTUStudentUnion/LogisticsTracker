"""Fixtures for the MCP tests: keys, servers acting for them, throwaway tools and an HTTP client."""

import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client

from apps.accounts import services
from apps.accounts.models import Role
from apps.catalog.models import Committee, Location
from apps.inventory.models import Item
from apps.loans import services as loan_services
from apps.mcp import protocol, registry, results
from apps.mcp.registry import ToolSpec
from apps.mcp.server import McpServer
from apps.storage import services as storage_services

ENDPOINT = "/api/mcp"
MODERN = protocol.LATEST_VERSION
LEGACY = "2025-06-18"


@pytest.fixture(autouse=True)
def clean_cache():
    """The rate limit counts in the cache, so no test may inherit another's requests."""
    cache.clear()
    yield
    cache.clear()


def modern(method: str, params: dict | None = None, *, request_id: Any = 1) -> dict:
    """A 2026-07-28 request: the version and capabilities travel in `params._meta`."""
    meta = {protocol.META_PROTOCOL_VERSION: MODERN, protocol.META_CLIENT_CAPABILITIES: {}}
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": {**(params or {}), "_meta": meta},
    }


def modern_headers(message: dict) -> dict[str, str]:
    """The headers a 2026-07-28 client repeats from the body."""
    headers = {"MCP-Protocol-Version": MODERN, "Mcp-Method": message["method"]}
    if message["method"] == "tools/call":
        headers["Mcp-Name"] = message["params"]["name"]
    return headers


def legacy(method: str, params: dict | None = None, *, request_id: Any = 1) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}


@dataclass
class Reply:
    """A response, with the JSON body decoded (None if it had none)."""

    response: Any
    body: Any = field(init=False)

    def __post_init__(self) -> None:
        raw = self.response.content
        self.body = json.loads(raw) if raw else None

    @property
    def status(self) -> int:
        return self.response.status_code

    def __getitem__(self, name: str) -> str:
        return self.response[name]

    def __contains__(self, name: str) -> bool:
        return name in self.response

    @property
    def result(self) -> dict:
        return self.body["result"]

    @property
    def error(self) -> dict:
        return self.body["error"]

    @property
    def structured(self) -> dict:
        return self.body["result"]["structuredContent"]


@pytest.fixture
def mcp():
    """`mcp(secret, message)` POSTs a message to the endpoint and returns a `Reply`.

    Headers for a 2026-07-28 message are added automatically; pass `headers=` to add or override
    them (a value of None removes one), `raw=` to send exact bytes, `authorization=` to send an
    exact Authorization header, or `path=` / `client=`. Other keywords go to the test client."""

    def _post(
        secret: str | None = None,
        message: Any = None,
        *,
        headers: dict | None = None,
        raw: bytes | str | None = None,
        path: str = ENDPOINT,
        client: Client | None = None,
        authorization: str | None = None,
        **extra: Any,
    ) -> Reply:
        client = client or Client()
        sent: dict[str, str | None] = {}
        if isinstance(message, dict) and "params" in message:
            meta = (message["params"] or {}).get("_meta", {})
            if meta.get(protocol.META_PROTOCOL_VERSION) == MODERN:
                sent.update(modern_headers(message))
        if secret is not None:
            sent["Authorization"] = authorization or f"Bearer {secret}"
        elif authorization is not None:
            sent["Authorization"] = authorization
        sent.update(headers or {})
        body = raw if raw is not None else json.dumps(message)
        response = client.post(
            path,
            data=body,
            content_type="application/json",
            headers={name: value for name, value in sent.items() if value is not None},
            **extra,
        )
        return Reply(response)

    return _post


@pytest.fixture
def issue_key():
    """`issue_key(user, "read_write")` creates an access key and returns the token and its secret,
    the token loaded the way a request loads it (with its owner and role)."""

    def _issue(user, scope="read", name="Test assistant"):
        issued = services.create_token(user, name=name, scope=scope)
        token, _user = services.authenticate_bearer(issued.secret)
        return token, issued.secret

    return _issue


@pytest.fixture
def make_server(issue_key):
    """`make_server(user, "read_write")` is the server a request with that user's key would get."""

    def _make(user, scope="read", name="Test assistant"):
        token, _secret = issue_key(user, scope, name)
        return McpServer(token)

    return _make


@pytest.fixture
def admin(make_user):
    return make_user("admin@example.com", role="Admin", display_name="Ada Admin")


@pytest.fixture
def viewer(make_user):
    return make_user("viewer@example.com", role="Viewer", display_name="Vic Viewer")


@pytest.fixture
def temp_tool():
    """Register throwaway tools for one test and take them out again, so the registry that the
    guard tests walk is the real one."""
    added: list[str] = []

    def _add(**overrides) -> ToolSpec:
        fields = {
            "name": "probe_tool",
            "title": "Probe",
            "description": "A tool made for a test.",
            "input_schema": registry.NO_ARGUMENTS,
            "handler": lambda ctx, arguments: {"ok": True},
            "permissions": ("inventory.view",),
        }
        spec = ToolSpec(**{**fields, **overrides})
        registry.register(spec)
        added.append(spec.name)
        return spec

    yield _add
    for name in added:
        registry.REGISTRY.pop(name, None)


# --- Data and calls for the read tools ---------------------------------------------------------
@pytest.fixture
def nobody(make_user):
    """Signed in and active, holding no permission at all."""
    role = Role.objects.create(name="Nobody", permissions=[])
    user = make_user("nobody@example.com")
    user.role = role
    user.save()
    return user


@pytest.fixture
def make_item(seeded):
    """`make_item("Stool", owned=10, damaged=1, location="Athena", owner="WIC", active=False)`."""

    def _make(
        name="Stool",
        owned=10,
        damaged=0,
        location="SU Store Room",
        owner=None,
        active=True,
        remarks="",
    ):
        return Item.objects.create(
            name=name,
            owner=Committee.objects.get(name=owner)
            if owner
            else Committee.objects.get(is_default_owner=True),
            location=Location.objects.get(name=location),
            owned_qty=owned,
            damaged_qty=damaged,
            remarks=remarks,
            is_active=active,
        )

    return _make


@pytest.fixture
def call():
    """`call(server, "get_item", id=3)` runs a tool and returns what it handed back, having checked
    that it succeeded, that its text is its structure, and that it stays within the size bound."""

    def _call(server, name, /, **arguments):
        outcome = server.call_tool(name, arguments)
        assert outcome["isError"] is False, outcome["content"][0]["text"]
        text = outcome["content"][0]["text"]
        assert json.loads(text) == outcome["structuredContent"]
        assert len(text.encode()) <= results.MAX_RESULT_BYTES
        return outcome["structuredContent"]

    return _call


@pytest.fixture
def call_refused():
    """`call_refused(server, "get_item", id=3)` runs a tool that must come back as a failure
    result, and returns its `{code, detail}`."""

    def _refused(server, name, /, **arguments):
        outcome = server.call_tool(name, arguments)
        assert outcome["isError"] is True, outcome
        assert outcome["content"][0]["text"] == outcome["structuredContent"]["error"]["detail"]
        return outcome["structuredContent"]["error"]

    return _refused


@pytest.fixture
def make_loan(seeded, today, staff):
    """`make_loan(member, [(stool, 2)], committee="WIC", state="on_loan")` creates a loan through
    the service and takes it as far as `state` (requested, approved, on_loan, rejected or
    cancelled). OSC staff decide it. Dates default to a loan wanted tomorrow, due in four days."""

    def _make(
        user,
        items,
        *,
        committee="WIC",
        state="requested",
        needed_from=None,
        due_date=None,
        **fields,
    ):
        loan = loan_services.create_loan(
            user=user,
            committee=Committee.objects.get(name=committee),
            contact_name=fields.pop("contact_name", "Contact Person"),
            needed_from=needed_from or today + timedelta(days=1),
            due_date=due_date or today + timedelta(days=4),
            lines=[{"item": item, "qty": qty} for item, qty in items],
            manager=user.has_permission("loans.manage"),
            **fields,
        )
        if state in ("approved", "on_loan"):
            loan_services.approve(loan, staff)
        if state == "on_loan":
            loan_services.issue(loan, staff)
        if state == "rejected":
            loan_services.reject(loan, staff, note="Not this week")
        if state == "cancelled":
            loan_services.cancel(loan, user, note="", by_requester=True)
        loan.refresh_from_db()
        return loan

    return _make


@pytest.fixture
def make_entry(seeded, today, staff):
    """`make_entry(member, "Folding chair", 6, state="completed")` creates a storage entry through
    the service and takes it as far as `state` (requested, approved, completed, rejected or
    cancelled). OSC staff decide it. A put-in by default, in Athena, for WIC."""

    def _make(
        user,
        name="Folding chair",
        qty=6,
        *,
        committee="WIC",
        location="Athena",
        direction="put_in",
        state="requested",
        **fields,
    ):
        entry = storage_services.create_entry(
            user=user,
            committee=Committee.objects.get(name=committee),
            name=name,
            location=Location.objects.get(name=location),
            direction=direction,
            qty=qty,
            contact_name=fields.pop("contact_name", "Contact Person"),
            **fields,
        )
        if state in ("approved", "completed"):
            storage_services.approve(entry, staff)
        if state == "completed":
            storage_services.complete(entry, staff)
        if state == "rejected":
            storage_services.reject(entry, staff, note="No room")
        if state == "cancelled":
            storage_services.cancel(entry, user, by_requester=True)
        entry.refresh_from_db()
        return entry

    return _make
