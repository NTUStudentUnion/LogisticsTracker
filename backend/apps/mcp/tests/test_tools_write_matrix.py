"""The write tools as a set: the catalogue, the permission matrix, and what every one must honour.

`test_registry.py` already proves that no write tool runs for a read-only key. This file pins down
the rest of what the owner decided about them, by walking the registry, so that a write tool added
later is held to the same rules: its permissions (written out here by hand and checked against the
REST action it mirrors), its annotations, and the bounds on what it accepts.
"""

import contextlib

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.permissions import READ_ONLY_CODES
from apps.loans.api import LoanViewSet
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.tools.support import EMAILED
from apps.storage.api import StorageEntryViewSet as StorageViewSet

pytestmark = pytest.mark.django_db

# Every write tool: the permission codes it needs (any one is enough), whether it is `destructive`
# (it cancels or rejects something, or changes the stock), and the REST action it mirrors. Spelled
# out so that changing who may do what, or how a tool is flagged, has to change this table too.
WRITE_CATALOGUE: dict[str, tuple[tuple[str, ...], bool, tuple[type, str]]] = {
    "request_loan": (("loans.request", "loans.manage"), False, (LoanViewSet, "create")),
    "cancel_loan": (("loans.request", "loans.manage"), True, (LoanViewSet, "cancel")),
    "approve_loan": (("loans.manage",), True, (LoanViewSet, "approve")),
    "reject_loan": (("loans.manage",), True, (LoanViewSet, "reject")),
    "issue_loan": (("loans.manage",), True, (LoanViewSet, "issue")),
    "record_loan_return": (("loans.manage",), True, (LoanViewSet, "record_return")),
    "request_storage_entry": (
        ("storage.request", "storage.manage"),
        False,
        (StorageViewSet, "create"),
    ),
    "cancel_storage_entry": (
        ("storage.request", "storage.manage"),
        True,
        (StorageViewSet, "cancel"),
    ),
    "approve_storage_entry": (("storage.manage",), False, (StorageViewSet, "approve")),
    "reject_storage_entry": (("storage.manage",), True, (StorageViewSet, "reject")),
    "complete_storage_entry": (("storage.manage",), True, (StorageViewSet, "complete")),
}
WRITE_TOOLS = sorted(name for name, spec in registry.REGISTRY.items() if spec.write)


def test_the_write_tools_are_exactly_the_catalogue():
    assert sorted(WRITE_CATALOGUE) == WRITE_TOOLS


@pytest.mark.parametrize("name", sorted(WRITE_CATALOGUE))
def test_each_write_tool_needs_what_the_catalogue_says(name):
    spec = registry.get(name)
    permissions, destructive, _rest = WRITE_CATALOGUE[name]
    assert spec.write is True
    assert spec.permissions == permissions
    assert not set(permissions) & READ_ONLY_CODES  # so a read-only key can never hold one
    assert spec.annotations()["destructiveHint"] is destructive
    assert spec.annotations()["idempotentHint"] is False
    assert spec.annotations()["readOnlyHint"] is False


@pytest.mark.parametrize("name", sorted(WRITE_CATALOGUE))
def test_each_write_tool_needs_the_same_permission_as_the_rest_action_it_mirrors(name):
    """The tool is the REST action by another route, so it must not be easier to reach."""
    viewset, action = WRITE_CATALOGUE[name][2]
    rest = viewset.permission_map[action]
    assert registry.get(name).permissions == ((rest,) if isinstance(rest, str) else tuple(rest))


@pytest.mark.parametrize("name", WRITE_TOOLS)
def test_every_write_tool_tells_the_model_to_check_with_the_person_first(name):
    spec = registry.get(name)
    assert "has agreed to it" in spec.description
    assert spec.user_text  # and that what it returns was typed by people (the note is appended)


# Calling these again after a reply was lost (a timeout, a dropped connection) makes a second record
# or a second batch, because each call is a new request and the service cannot tell a retry from
# one; the model is told what to look at first. Every other write tool changes a record's status,
# and the status check refuses a repeat (`wrong_status`, tested with each tool), so it is safe.
# Spelled out so a new write tool has to be put on one side or the other.
CREATES_EACH_TIME = {
    "request_loan": "list_loans",
    "request_storage_entry": "list_storage_entries",
    "record_loan_return": "get_loan",
}
REFUSES_A_REPEAT = [
    "approve_loan",
    "reject_loan",
    "cancel_loan",
    "issue_loan",
    "approve_storage_entry",
    "reject_storage_entry",
    "cancel_storage_entry",
    "complete_storage_entry",
]


def test_every_write_tool_is_either_safe_to_repeat_or_gives_retry_guidance():
    assert sorted([*CREATES_EACH_TIME, *REFUSES_A_REPEAT]) == WRITE_TOOLS


@pytest.mark.parametrize(("name", "look_with"), sorted(CREATES_EACH_TIME.items()))
def test_a_tool_that_makes_a_new_record_each_call_says_to_look_before_trying_again(name, look_with):
    description = registry.get(name).description
    assert "no reply" in description
    assert f"with {look_with} before calling this again" in description
    assert "second" in description or "twice" in description  # and why: what a repeat would do


@pytest.mark.parametrize("name", REFUSES_A_REPEAT)
def test_the_other_write_tools_do_not_ask_for_retry_guidance_they_do_not_need(name):
    assert "no reply" not in registry.get(name).description


@pytest.mark.parametrize("name", WRITE_TOOLS)
def test_text_that_is_emailed_out_is_flagged_as_such_where_the_model_reads_it(name):
    """A note or reason goes into an email, exactly as written, to people who may be outside the
    union; an address given for the contact is mailed too. A model steered by text it read could use
    either to get data out, so the tool says what the field is and what not to put in it."""
    spec = registry.get(name)
    properties = spec.input_schema["properties"]
    if {"note", "reason"} & set(properties):
        assert EMAILED in spec.description
    if "contact_email" in properties:
        assert "may be outside the union, so use only an address the person gave you" in (
            spec.description
        )
        assert "outside the union" in properties["contact_email"]["description"]


def test_the_warning_about_emailed_text_says_where_it_goes_and_what_to_leave_out():
    assert "exactly as written" in EMAILED
    assert "outside the union" in EMAILED
    assert "other people's loans or contacts" in EMAILED


def schema_problems(schema, path="") -> list[str]:
    """Where a schema lets in something unbounded: a string without `maxLength`, a number without
    both limits, an array without `maxItems`, an object that allows unknown keys."""
    problems = []
    kind = schema.get("type")
    if kind == "string" and "enum" not in schema and "maxLength" not in schema:
        problems.append(f"{path}: a string with no maxLength")
    if kind == "integer" and not {"minimum", "maximum"} <= set(schema):
        problems.append(f"{path}: an integer with no minimum and maximum")
    if kind == "array":
        if "maxItems" not in schema:
            problems.append(f"{path}: an array with no maxItems")
        problems += schema_problems(schema["items"], f"{path}[]")
    if kind == "object":
        if schema.get("additionalProperties") is not False:
            problems.append(f"{path}: an object that allows unknown keys")
        for name, child in schema.get("properties", {}).items():
            problems += schema_problems(child, f"{path}.{name}")
    return problems


@pytest.mark.parametrize("name", WRITE_TOOLS)
def test_everything_a_write_tool_accepts_is_bounded(name):
    assert schema_problems(registry.get(name).input_schema, name) == []


def test_the_bounds_check_notices_what_it_is_for():
    assert schema_problems({"type": "string"}, "x")
    assert schema_problems({"type": "integer", "minimum": 1}, "x")
    assert schema_problems({"type": "array", "items": {"type": "string", "maxLength": 3}}, "x")
    assert schema_problems({"type": "object", "properties": {}}, "x")
    assert (
        schema_problems(
            {"type": "object", "additionalProperties": False, "properties": {"a": {"enum": [1]}}},
            "x",
        )
        == []
    )


# --- The permission matrix ----------------------------------------------------------------------
@pytest.fixture
def people(nobody, member, viewer, staff, admin):
    return {"nobody": nobody, "member": member, "viewer": viewer, "staff": staff, "admin": admin}


def may_write(user, scope: str, name: str) -> bool:
    """Whether this key should be able to use the tool: from the role's permissions and the scope
    alone, never by asking the registry."""
    if scope == "read":
        return False
    return bool(set(user.permission_codes) & set(WRITE_CATALOGUE[name][0]))


@pytest.mark.parametrize("who", ["nobody", "member", "viewer", "staff", "admin"])
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_who_sees_and_who_can_run_each_write_tool(who, scope, people, make_server):
    """Calling with no arguments reaches the tool only if the key may use it: then the arguments
    (or the missing record) are what is complained about, never the permission."""
    user = people[who]
    server = make_server(user, scope)
    listed = {tool["name"] for tool in server.list_tools()}
    for name in WRITE_TOOLS:
        expected = may_write(user, scope, name)
        assert (name in listed) is expected, name
        try:
            outcome = server.call_tool(name, {})
        except ProtocolError as problem:  # it got as far as its arguments
            assert expected and problem.code == INVALID_PARAMS, name
            continue
        error = outcome["structuredContent"]["error"]
        assert outcome["isError"] is True
        assert (error["code"] == "forbidden") is (not expected), (name, error)
        if not expected:
            assert "You do not have permission" in error["detail"]


@pytest.mark.parametrize("name", WRITE_TOOLS)
def test_a_refused_call_writes_nothing(name, people, make_server):
    """Whoever is refused, and however: no INSERT, UPDATE or DELETE besides the key's own record."""
    for who, scope in (("viewer", "read_write"), ("admin", "read"), ("nobody", "read_write")):
        server = make_server(people[who], scope)
        with CaptureQueriesContext(connection) as queries, contextlib.suppress(ProtocolError):
            server.call_tool(name, {})
        writes = [
            q["sql"][:60]
            for q in queries.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
            and "accounts_accesstoken" not in q["sql"]
        ]
        assert writes == [], (name, who, scope)
