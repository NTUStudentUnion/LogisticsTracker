"""The read tools as a set: the catalogue, the permission matrix, and what every one must honour.

The per-tool files test what each tool returns. This file walks them all, so that a tool added later
is held to the same rules (the catalogue test fails until it is listed here, with its permissions
written out by hand rather than copied from the registry it checks).
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.permissions import READ_ONLY_CODES
from apps.mcp import registry, results
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError

pytestmark = pytest.mark.django_db

ANY = None  # no permission needed

# Every read tool and the permission codes it needs, any one of which is enough. Spelled out here on
# purpose: changing who may read what must be a decision, so it has to change this table too.
CATALOGUE: dict[str, set[str] | None] = {
    "whoami": ANY,
    "get_dashboard_summary": ANY,
    "list_committees": ANY,
    "list_locations": ANY,
    "list_conditions": ANY,
    "search_inventory": {"inventory.view"},
    "get_item": {"inventory.view"},
    "list_loans": {"loans.view", "loans.view_all"},
    "get_loan": {"loans.view", "loans.view_all"},
    "list_storage_entries": {"storage.view", "storage.view_all"},
    "get_storage_entry": {"storage.view", "storage.view_all"},
    "list_stored_items": {"storage.view", "storage.view_all"},
}
READ_TOOLS = sorted(name for name, spec in registry.REGISTRY.items() if not spec.write)


def test_the_read_tools_are_exactly_the_catalogue():
    assert sorted(CATALOGUE) == READ_TOOLS


@pytest.mark.parametrize("name", sorted(CATALOGUE))
def test_each_tool_needs_the_permissions_the_catalogue_says(name):
    spec = registry.get(name)
    needed = CATALOGUE[name]
    assert set(spec.permissions) == (needed or set())
    assert set(spec.permissions) <= READ_ONLY_CODES


@pytest.fixture
def records(make_item, make_loan, make_entry, member):
    """One item, loan and storage entry for WIC, so every tool has something to read."""
    item = make_item("Stool", owned=10)
    loan = make_loan(member, [(item, 1)])
    entry = make_entry(member, "Folding chair", 2, state="completed")
    return {"item": item, "loan": loan, "entry": entry}


def sample_arguments(name: str, records: dict) -> dict:
    return {
        "get_item": {"id": records["item"].pk},
        "get_loan": {"id": records["loan"].pk},
        "get_storage_entry": {"id": records["entry"].pk},
    }.get(name, {})


@pytest.fixture
def people(nobody, member, viewer, staff, admin):
    return {"nobody": nobody, "member": member, "viewer": viewer, "staff": staff, "admin": admin}


def may_read(user, scope: str, name: str) -> bool:
    """Whether this key should be able to use `name`: worked out from the role's permissions and
    the scope alone, never by asking the registry."""
    held = set(user.permission_codes)
    if scope == "read":
        held &= READ_ONLY_CODES
    needed = CATALOGUE[name]
    return needed is ANY or bool(held & needed)


@pytest.mark.parametrize("who", ["nobody", "member", "viewer", "staff", "admin"])
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_the_permission_matrix(who, scope, people, records, make_server):
    """Who sees, and who can run, each read tool; and the refusal says so and shows no data."""
    user = people[who]
    server = make_server(user, scope)
    listed = {tool["name"] for tool in server.list_tools()}
    for name in READ_TOOLS:
        expected = may_read(user, scope, name)
        assert (name in listed) is expected, name
        outcome = server.call_tool(name, sample_arguments(name, records))
        if expected:
            assert outcome["isError"] is False, (name, outcome["content"][0]["text"])
        else:
            assert (
                outcome["isError"] is True
                and outcome["structuredContent"]["error"]["code"] == "forbidden"
            )
            assert "You do not have permission" in outcome["content"][0]["text"]
            for private in ("Stool", "Folding chair", "Wendy", "WIC"):
                assert private not in outcome["content"][0]["text"], name


def test_a_member_and_a_viewer_and_staff_see_the_tools_the_seeded_roles_promise(
    people, make_server
):
    """The matrix above, for the seeded roles, in words: a quick check that it is not vacuous."""
    shown = {who: {t["name"] for t in make_server(people[who]).list_tools()} for who in people}
    assert shown["nobody"] == {
        "whoami",
        "get_dashboard_summary",
        "list_committees",
        "list_locations",
        "list_conditions",
    }
    assert shown["member"] == shown["viewer"] == shown["staff"] == set(READ_TOOLS)


@pytest.mark.parametrize("name", READ_TOOLS)
def test_a_read_tool_runs_no_write_query(name, records, people, make_server):
    """Looking must never change anything: no INSERT, UPDATE or DELETE while a read tool runs."""
    server = make_server(people["admin"], "read")
    with CaptureQueriesContext(connection) as queries:
        outcome = server.call_tool(name, sample_arguments(name, records))
    assert outcome["isError"] is False
    writes = [
        q["sql"][:80]
        for q in queries.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "TRUNCATE"))
    ]
    assert writes == []


@pytest.mark.parametrize("name", READ_TOOLS)
def test_every_result_is_text_and_structure_that_agree_and_within_the_bound(
    name, records, people, make_server
):
    import json

    outcome = make_server(people["admin"], "read").call_tool(name, sample_arguments(name, records))
    text = outcome["content"][0]["text"]
    assert len(outcome["content"]) == 1 and outcome["content"][0]["type"] == "text"
    assert json.loads(text) == outcome["structuredContent"]
    assert len(text.encode()) <= results.MAX_RESULT_BYTES


LISTS = [name for name in READ_TOOLS if "page" in registry.get(name).input_schema["properties"]]


def test_the_list_tools_are_the_ones_the_catalogue_says():
    assert set(LISTS) == {
        "search_inventory",
        "list_loans",
        "list_storage_entries",
        "list_stored_items",
        "list_committees",
        "list_locations",
        "list_conditions",
    }


@pytest.mark.parametrize("name", LISTS)
def test_every_list_tool_is_bounded_and_says_where_it_is(name, records, people, make_server):
    properties = registry.get(name).input_schema["properties"]
    assert properties["limit"]["maximum"] == results.MAX_LIMIT
    assert 1 <= properties["limit"]["default"] <= results.MAX_LIMIT
    assert properties["page"]["minimum"] == 1
    assert properties["page"]["maximum"] == results.MAX_PAGE

    server = make_server(people["admin"], "read")
    page = server.call_tool(name, {})["structuredContent"]
    assert set(page) == {"items", "total", "page", "limit", "has_more"}
    assert page["page"] == 1 and page["limit"] == properties["limit"]["default"]
    assert page["total"] >= len(page["items"]) >= 1

    for too_big in (
        {"limit": results.MAX_LIMIT + 1},
        {"limit": 0},
        {"page": 0},
        # odd but valid JSON: a page no database could take as an offset is refused as bad
        # arguments, not met with an internal error
        {"page": results.MAX_PAGE + 1},
        {"page": 10**30},
        {"page": 1e30},
    ):
        with pytest.raises(ProtocolError) as caught:
            server.call_tool(name, too_big)
        assert caught.value.code == INVALID_PARAMS


@pytest.mark.parametrize("name", LISTS)
def test_a_page_past_the_end_is_empty_not_an_error(name, records, people, make_server):
    page = make_server(people["admin"], "read").call_tool(name, {"page": 999})["structuredContent"]
    assert page["items"] == [] and page["has_more"] is False and page["page"] == 999


@pytest.mark.parametrize("name", READ_TOOLS)
def test_a_read_tool_refuses_an_argument_it_does_not_declare(name, records, people, make_server):
    with pytest.raises(ProtocolError) as caught:
        make_server(people["admin"], "read").call_tool(
            name, {**sample_arguments(name, records), "surprise": 1}
        )
    assert caught.value.code == INVALID_PARAMS


@pytest.mark.parametrize("name", READ_TOOLS)
def test_every_read_tool_tells_the_model_that_the_text_it_returns_is_data(name):
    """Every read tool returns names or notes that people typed, so none may opt out."""
    spec = registry.get(name)
    assert spec.user_text is True
    assert registry.USER_TEXT_NOTE in spec.definition()["description"]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_item", {"id"}),
        ("get_loan", {"id", "reference"}),
        ("get_storage_entry", {"id", "reference"}),
    ],
)
def test_a_tool_that_finds_one_record_takes_an_id_and_where_there_is_one_a_reference(
    name, arguments
):
    assert set(registry.get(name).input_schema["properties"]) == arguments
