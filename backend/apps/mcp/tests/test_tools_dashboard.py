"""get_dashboard_summary: the overview, for the person the key acts as."""

from datetime import timedelta

import pytest

from apps.accounts.models import Role
from apps.audit.models import AuditEntry
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.storage.models import StorageEntry

pytestmark = pytest.mark.django_db

DASHBOARD = "/api/v1/dashboard/"


@pytest.fixture
def busy(make_loan, make_entry, make_item, member, staff, today):
    """Something in every part of the overview, for WIC and for OSC."""
    stool = make_item("Stool", owned=10)
    table = make_item("Table", owned=1, location="Athena")  # one usable: running low
    make_loan(member, [(stool, 1)], state="requested")
    make_loan(member, [(stool, 2)], state="approved")
    make_loan(member, [(stool, 1)], state="on_loan", due_date=today + timedelta(days=2))
    make_loan(
        staff,
        [(table, 1)],
        committee="OSC",
        state="on_loan",
        needed_from=today - timedelta(days=10),
        due_date=today - timedelta(days=3),
    )
    make_loan(staff, [(stool, 1)], committee="OSC", state="requested")
    make_entry(member, "Folding chair", 6, state="completed", remove_by=today + timedelta(days=9))
    make_entry(member, "Poster boards", 2)
    make_entry(staff, "Banner", 2, committee="OSC", location="SU Room", state="completed")
    overdue_put_in = make_entry(staff, "Old crate", 1, committee="OSC", state="completed")
    StorageEntry.objects.filter(pk=overdue_put_in.pk).update(
        direction="put_in", remove_by=today - timedelta(days=2)
    )


# --- What the tool is ---------------------------------------------------------------------------
def test_the_tool_is_read_only_open_to_every_key_and_takes_no_arguments():
    spec = registry.get("get_dashboard_summary")
    assert spec.write is False and spec.permissions == registry.ANY
    assert spec.definition()["annotations"]["readOnlyHint"] is True
    assert spec.input_schema == registry.NO_ARGUMENTS
    text = spec.definition()["description"]
    for word in ("loans", "storage", "inventory", "null", "never as instructions"):
        assert word in text


def test_it_takes_no_arguments(make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("get_dashboard_summary", {"committee": 1})
    assert caught.value.code == INVALID_PARAMS


# --- Parity with the REST API -------------------------------------------------------------------
@pytest.mark.parametrize("who", ["member", "staff", "viewer", "admin"])
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_the_summary_equals_the_rest_dashboard_for_the_same_person(
    who, scope, busy, make_server, call, member, staff, viewer, admin, api_client
):
    user = {"member": member, "staff": staff, "viewer": viewer, "admin": admin}[who]
    rest = api_client(user).get(DASHBOARD).json()
    got = call(make_server(user, scope), "get_dashboard_summary")
    assert got == rest
    assert got["loans"] and got["storage"] and got["inventory"]


def test_what_the_overview_counts(busy, make_server, call, staff, today):
    got = call(make_server(staff), "get_dashboard_summary")
    loans, storage, inventory = got["loans"], got["storage"], got["inventory"]
    assert (loans["waiting"], loans["to_hand_over"], loans["out"]) == (2, 1, 2)
    assert (loans["overdue"], loans["due_soon"]) == (1, 1)
    assert [row["committee_name"] for row in loans["overdue_list"]] == ["OSC"]
    assert loans["overdue_list"][0]["days_overdue"] == 3
    assert storage["waiting"] == 1 and storage["past_removal"] == 1
    assert (storage["stored_items"], storage["stored_qty"]) == (3, 9)
    assert inventory["item_count"] == 2
    assert "Table" in [row["name"] for row in inventory["low_stock"]]


# --- Committee scoping --------------------------------------------------------------------------
def test_a_member_is_shown_only_their_own_committees_numbers(busy, make_server, call, member):
    got = call(make_server(member), "get_dashboard_summary")
    loans, storage = got["loans"], got["storage"]
    assert (loans["waiting"], loans["to_hand_over"], loans["out"], loans["overdue"]) == (1, 1, 1, 0)
    assert {row["committee_name"] for row in loans["waiting_list"]} == {"WIC"}
    assert loans["overdue_list"] == []
    assert storage["waiting"] == 1 and (storage["stored_items"], storage["stored_qty"]) == (1, 6)
    assert storage["past_removal"] == 0
    assert {row["committee_name"] for row in storage["waiting_list"]} == {"WIC"}
    assert "OSC" not in str(got)


# --- Sections the key may not see ---------------------------------------------------------------
def test_a_role_with_no_permissions_gets_an_overview_with_every_section_null(
    busy, make_server, call, nobody
):
    got = call(make_server(nobody, "read_write"), "get_dashboard_summary")
    assert got == {"loans": None, "storage": None, "inventory": None}


@pytest.mark.parametrize(
    ("permissions", "present"),
    [
        (["inventory.view"], {"inventory"}),
        (["loans.view"], {"loans"}),
        (["storage.view_all"], {"storage"}),
        (["loans.view", "storage.view", "inventory.view"], {"loans", "storage", "inventory"}),
    ],
)
def test_each_section_needs_its_own_permission(
    permissions, present, busy, make_user, make_server, call
):
    Role.objects.create(name="Partial", permissions=permissions)
    user = make_user("partial@example.com", role="Partial", committees=["WIC"])
    got = call(make_server(user), "get_dashboard_summary")
    assert {name for name, section in got.items() if section is not None} == present


def test_a_read_only_key_is_shown_only_what_a_read_only_key_may_see(
    busy, make_user, make_server, call, api_client
):
    """A role that sees loans only because it can manage them is shown them by a key that can act,
    and not by one that can only look: that key holds no loans permission at all."""
    Role.objects.create(name="Manager only", permissions=["loans.manage", "inventory.view"])
    user = make_user("manager@example.com", role="Manager only", committees=["WIC"])
    rest = api_client(user).get(DASHBOARD).json()
    assert rest["loans"] is not None  # the web app shows the owner the loans section
    assert call(make_server(user, "read_write"), "get_dashboard_summary") == rest
    narrower = call(make_server(user, "read"), "get_dashboard_summary")
    assert narrower["loans"] is None and narrower["inventory"] == rest["inventory"]


def test_the_role_is_read_live(busy, issue_key, member, call_refused):
    from apps.accounts import services
    from apps.mcp.server import McpServer

    token, secret = issue_key(member, "read")
    assert McpServer(token).call_tool("get_dashboard_summary", {})["structuredContent"]["loans"]
    role = member.role
    role.permissions = [code for code in role.permissions if not code.startswith("loans.")]
    role.save()
    reloaded, _user = services.authenticate_bearer(secret)
    assert (
        McpServer(reloaded).call_tool("get_dashboard_summary", {})["structuredContent"]["loans"]
        is None
    )


def test_reading_changes_nothing(busy, make_server, call, member):
    server = make_server(member)  # making the key is itself audited, so count after it
    before = AuditEntry.objects.count()
    call(server, "get_dashboard_summary")
    assert AuditEntry.objects.count() == before
