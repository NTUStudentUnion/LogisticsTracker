"""Fixtures for the MCP tests: keys, servers acting for them, and throwaway tools."""

import pytest

from apps.accounts import services
from apps.mcp import registry
from apps.mcp.registry import ToolSpec
from apps.mcp.server import McpServer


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
