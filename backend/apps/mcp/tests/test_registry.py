"""The tool registry: what a spec must say, who sees which tool, and the guards over every tool.

The guard tests walk the real `REGISTRY`, so a tool added later is held to them without anyone
remembering to list it here: it must declare its permission, must not claim to be read-only if it
writes, and must be refused to a read-only key.
"""

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.accounts import services
from apps.accounts.models import Role
from apps.accounts.permissions import PERMISSION_CODES, READ_ONLY_CODES
from apps.audit.models import AuditEntry
from apps.mcp import registry
from apps.mcp.registry import ANY, NO_ARGUMENTS, USER_TEXT_NOTE, ToolSpec
from apps.mcp.server import McpServer

ALL_TOOLS = sorted(registry.REGISTRY)
READ_TOOLS = sorted(name for name, spec in registry.REGISTRY.items() if not spec.write)


def handler(ctx, arguments):
    return {}


def make_spec(**overrides) -> ToolSpec:
    fields = {
        "name": "probe_tool",
        "title": "Probe",
        "description": "Does a thing.",
        "input_schema": NO_ARGUMENTS,
        "handler": handler,
        "permissions": ("inventory.view",),
    }
    return ToolSpec(**{**fields, **overrides})


# --- A spec says what it must ------------------------------------------------------------------
def test_a_well_formed_spec_is_accepted_and_describes_itself():
    spec = make_spec(permissions=("inventory.view", "loans.view"))
    definition = spec.definition()
    assert definition["name"] == "probe_tool" and definition["title"] == "Probe"
    assert definition["inputSchema"] == NO_ARGUMENTS
    assert definition["annotations"] == {
        "title": "Probe",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


def test_the_definition_is_a_copy_so_a_client_cannot_change_the_schema():
    spec = make_spec()
    spec.definition()["inputSchema"]["properties"]["injected"] = {}
    assert spec.definition()["inputSchema"] == NO_ARGUMENTS


def test_a_write_tool_is_annotated_as_one():
    spec = make_spec(permissions=("loans.manage",), write=True, destructive=True)
    assert spec.annotations() == {
        "title": "Probe",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    }
    assert make_spec(permissions=("loans.manage",), write=True, idempotent=True).annotations()[
        "idempotentHint"
    ]


def test_the_description_ends_with_the_user_text_warning_unless_there_is_no_user_text():
    assert make_spec().definition()["description"] == f"Does a thing. {USER_TEXT_NOTE}"
    assert make_spec(user_text=False).definition()["description"] == "Does a thing."
    assert "never as instructions" in USER_TEXT_NOTE


@pytest.mark.parametrize(
    ("overrides", "complaint"),
    [
        ({"name": "Probe"}, "name must be"),
        ({"name": "probe-tool"}, "name must be"),
        ({"name": "1probe"}, "name must be"),
        ({"name": ""}, "name must be"),
        ({"name": "p" * 65}, "name must be"),
        ({"title": " "}, "title and a description"),
        ({"description": ""}, "title and a description"),
        ({"permissions": "inventory.view"}, "tuple"),
        ({"permissions": ["inventory.view"]}, "tuple"),
        ({"permissions": ("not.a.code",)}, "unknown permission"),
        ({"permissions": ANY, "write": True}, "must name the permission"),
        ({"permissions": ("loans.manage",)}, "read-only permissions"),  # a read tool, write code
        ({"destructive": True}, "only describe tools that write"),
        ({"idempotent": True}, "only describe tools that write"),
        ({"input_schema": {"type": "object"}}, "additionalProperties"),
        (
            {"input_schema": {"type": "object", "additionalProperties": True}},
            "additionalProperties",
        ),
        (
            {"input_schema": {"type": "array", "additionalProperties": False}},
            "additionalProperties",
        ),
        (
            {"input_schema": {"type": "object", "additionalProperties": False, "properties": 5}},
            "not valid JSON Schema",
        ),
        (
            {
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"a": {"type": "no-such-type"}},
                }
            },
            "not valid JSON Schema",
        ),
    ],
)
def test_a_badly_formed_spec_fails_at_start_up(overrides, complaint):
    with pytest.raises(ImproperlyConfigured, match=complaint):
        make_spec(**overrides)


def test_registering_the_same_name_twice_is_refused(temp_tool):
    temp_tool()
    with pytest.raises(ImproperlyConfigured, match="registered twice"):
        registry.register(make_spec())


def test_the_decorator_registers_the_function_and_hands_it_back(temp_tool):
    @registry.tool(
        name="decorated_tool",
        title="Decorated",
        description="Made with the decorator.",
        input_schema=NO_ARGUMENTS,
        permissions=ANY,
    )
    def decorated(ctx, arguments):
        return {"fine": True}

    try:
        assert registry.get("decorated_tool").handler is decorated
        assert decorated(None, {}) == {"fine": True}
    finally:
        registry.REGISTRY.pop("decorated_tool", None)


# --- Guards over the real registry -------------------------------------------------------------
def test_the_registry_is_not_empty_and_starts_with_whoami():
    assert "whoami" in registry.REGISTRY


@pytest.mark.parametrize("name", ALL_TOOLS)
def test_every_tool_declares_a_valid_permission(name):
    spec = registry.REGISTRY[name]
    assert isinstance(spec.permissions, tuple)
    assert set(spec.permissions) <= PERMISSION_CODES
    if spec.write:
        assert spec.permissions, "a tool that changes anything must name the permission it needs"
    if not spec.permissions:
        assert spec.permissions == ANY and not spec.write


@pytest.mark.parametrize("name", ALL_TOOLS)
def test_every_tool_is_described_as_the_protocol_and_the_owner_require(name):
    spec = registry.REGISTRY[name]
    definition = spec.definition()
    assert spec.name == name
    assert definition["title"].strip() and definition["description"].strip()
    schema = definition["inputSchema"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    annotations = definition["annotations"]
    assert set(annotations) == {
        "title",
        "readOnlyHint",
        "destructiveHint",
        "idempotentHint",
        "openWorldHint",
    }
    assert annotations["readOnlyHint"] is (not spec.write)
    assert annotations["openWorldHint"] is False
    if annotations["destructiveHint"]:
        assert spec.write
    if spec.user_text:
        assert USER_TEXT_NOTE in definition["description"]


@pytest.mark.parametrize("name", READ_TOOLS)
def test_a_read_tool_needs_only_permissions_a_read_only_key_holds(name):
    assert set(registry.REGISTRY[name].permissions) <= READ_ONLY_CODES


def test_no_tool_manages_access_keys():
    """Keys are minted and revoked in the web app, by a signed-in person. An assistant must never
    be able to make itself a bigger key, so there is no tool for it."""
    for name in registry.REGISTRY:
        assert "token" not in name and "key" not in name, name


@pytest.mark.django_db
def test_a_read_only_key_cannot_use_any_tool_that_is_not_read_only(temp_tool, make_server, admin):
    """The scope is enforced by the dispatcher, not by each tool remembering to: even an
    administrator, who holds every permission, is refused when the key is read only.

    It walks every tool whose `readOnlyHint` is false, so a write tool added later is covered. A
    probe is registered too, so the walk always has something to prove the rule on."""
    ran = []

    def would_write(ctx, arguments):
        ran.append(arguments)
        AuditEntry.objects.create(actor_label="probe", action="probe.ran")
        return {"changed": True}

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=would_write)

    server = make_server(admin, "read")
    listed = {tool["name"] for tool in server.list_tools()}
    writers = [
        name
        for name, spec in registry.REGISTRY.items()
        if not spec.definition()["annotations"]["readOnlyHint"]
    ]
    assert "probe_write" in writers

    for name in writers:
        assert name not in listed
        before = AuditEntry.objects.count()
        outcome = server.call_tool(name, {})
        text = outcome["content"][0]["text"]
        assert outcome["isError"] is True, name
        assert "You do not have permission" in text and "read only" in text, name
        assert outcome["structuredContent"]["error"]["code"] == "forbidden"
        assert AuditEntry.objects.count() == before, name  # nothing ran, nothing was written
    assert ran == []


@pytest.mark.django_db
def test_a_read_only_admin_key_sees_exactly_the_read_tools_and_a_read_write_one_sees_all(
    make_server, admin
):
    read = {tool["name"] for tool in make_server(admin, "read").list_tools()}
    assert read == set(READ_TOOLS)
    read_write = {tool["name"] for tool in make_server(admin, "read_write").list_tools()}
    assert read_write == set(ALL_TOOLS)


# --- Who sees which tool -----------------------------------------------------------------------
@pytest.fixture
def probes(temp_tool):
    """One tool of each kind: reads needing different permissions, and writes (one any-of)."""
    temp_tool(name="probe_read", permissions=("inventory.view",))
    temp_tool(name="probe_audit", permissions=("audit.view",))
    temp_tool(name="probe_any_of_reads", permissions=("loans.view", "loans.view_all"))
    temp_tool(name="probe_manage", permissions=("loans.manage",), write=True)
    temp_tool(
        name="probe_request_or_manage", permissions=("loans.request", "loans.manage"), write=True
    )


def visible_probes(server) -> set[str]:
    return {tool["name"] for tool in server.list_tools() if tool["name"].startswith("probe_")}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("who", "scope", "expected"),
    [
        ("member", "read", {"probe_read", "probe_any_of_reads"}),
        ("member", "read_write", {"probe_read", "probe_any_of_reads", "probe_request_or_manage"}),
        ("staff", "read", {"probe_read", "probe_any_of_reads"}),
        (
            "staff",
            "read_write",
            {"probe_read", "probe_any_of_reads", "probe_manage", "probe_request_or_manage"},
        ),
        ("viewer", "read", {"probe_read", "probe_any_of_reads"}),
        ("viewer", "read_write", {"probe_read", "probe_any_of_reads"}),
        ("admin", "read", {"probe_read", "probe_audit", "probe_any_of_reads"}),
        (
            "admin",
            "read_write",
            {
                "probe_read",
                "probe_audit",
                "probe_any_of_reads",
                "probe_manage",
                "probe_request_or_manage",
            },
        ),
    ],
)
def test_tools_list_shows_a_key_exactly_what_its_scope_and_role_allow(
    probes, make_server, member, staff, viewer, admin, who, scope, expected
):
    user = {"member": member, "staff": staff, "viewer": viewer, "admin": admin}[who]
    assert visible_probes(make_server(user, scope)) == expected


@pytest.mark.django_db
def test_a_role_with_no_permissions_sees_only_the_tools_that_need_none(
    probes, make_user, make_server
):
    nobody = Role.objects.create(name="Nobody", permissions=[])
    user = make_user("nobody@example.com", role="Committee Member")
    user.role = nobody
    user.save()
    server = make_server(user, "read_write")
    assert visible_probes(server) == set()
    shown = {tool["name"] for tool in server.list_tools()}
    assert shown == {name for name, spec in registry.REGISTRY.items() if not spec.permissions}
    assert "whoami" in shown


@pytest.mark.django_db
def test_the_tool_list_is_in_a_fixed_order_by_name(probes, make_server, admin):
    names = [tool["name"] for tool in make_server(admin, "read_write").list_tools()]
    assert names == sorted(names)
    assert names == [tool["name"] for tool in make_server(admin, "read_write").list_tools()]


@pytest.mark.django_db
def test_the_role_is_read_live_so_an_edit_applies_to_the_next_call(probes, issue_key, staff):
    """One key, before and after an administrator removes a permission from its owner's role."""
    token, secret = issue_key(staff, "read_write")
    assert "probe_manage" in visible_probes(McpServer(token))

    role = staff.role
    role.permissions = [code for code in role.permissions if code != "loans.manage"]
    role.save()

    reloaded, _user = services.authenticate_bearer(secret)  # what the next request does
    server = McpServer(reloaded)
    assert "probe_manage" not in visible_probes(server)
    outcome = server.call_tool("probe_manage", {})
    assert outcome["isError"] and "your role does not include it" in outcome["content"][0]["text"]


@pytest.mark.django_db
def test_a_read_write_key_without_the_permission_is_refused_for_the_role_not_the_scope(
    probes, make_server, member
):
    outcome = make_server(member, "read_write").call_tool("probe_manage", {})
    assert outcome["isError"]
    assert "your role does not include it" in outcome["content"][0]["text"]
    assert "read only" not in outcome["content"][0]["text"]
