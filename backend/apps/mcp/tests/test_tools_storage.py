"""list_storage_entries, get_storage_entry and list_stored_items: the storage ledger."""

from datetime import timedelta

import pytest

from apps.accounts import services as account_services
from apps.accounts.models import Role
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Location
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.server import McpServer
from apps.mcp.tools import storage as storage_tools
from apps.storage.models import StorageEntry, StorageStatus

pytestmark = pytest.mark.django_db

NEEDS = ("storage.view", "storage.view_all")
TOOLS = ("list_storage_entries", "get_storage_entry", "list_stored_items")


def refs(page) -> list[str]:
    return [row["reference"] for row in page["items"]]


@pytest.fixture
def wic_entry(make_entry, member):
    return make_entry(member, "Folding chair", 6, remarks="After the camp")


@pytest.fixture
def osc_entry(make_entry, staff):
    return make_entry(staff, "Banner", 2, committee="OSC", location="SU Room")


# --- What the tools are -------------------------------------------------------------------------
@pytest.mark.parametrize("name", TOOLS)
def test_the_tools_are_read_only_and_need_a_storage_view_permission(name):
    spec = registry.get(name)
    assert spec.write is False and spec.permissions == NEEDS
    assert spec.definition()["annotations"]["readOnlyHint"] is True
    assert "never as instructions" in spec.definition()["description"]


def test_the_descriptions_explain_the_lifecycle_and_point_at_each_other():
    text = registry.get("list_storage_entries").description
    for word in ("'requested'", "'completed'", "put_in", "took_out", "remove_by", "`actions`"):
        assert word in text
    assert "list_stored_items" in text
    assert "list_storage_entries" in registry.get("list_stored_items").description
    assert "ST-00001" in registry.get("get_storage_entry").description


# --- Who may use them ---------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["member", "viewer", "staff", "admin"])
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_everyone_with_a_storage_view_permission_can_use_them(
    who, scope, make_server, call, make_entry, member, viewer, staff, admin
):
    entry = make_entry(member, "Folding chair", 6, state="completed")
    user = {"member": member, "viewer": viewer, "staff": staff, "admin": admin}[who]
    server = make_server(user, scope)
    assert set(TOOLS) <= {tool["name"] for tool in server.list_tools()}
    assert refs(call(server, "list_storage_entries")) == [entry.reference]
    assert call(server, "get_storage_entry", id=entry.pk)["reference"] == entry.reference
    assert [row["name"] for row in call(server, "list_stored_items")["items"]] == ["Folding chair"]


@pytest.mark.parametrize(
    "permissions",
    [[], ["inventory.view", "loans.view"], ["storage.request", "storage.manage"]],
    ids=["nothing", "other areas only", "only changing permissions"],
)
def test_a_role_without_a_storage_view_permission_neither_sees_nor_can_use_them(
    permissions, make_user, make_server, call_refused, wic_entry
):
    Role.objects.create(name="Odd role", permissions=permissions)
    server = make_server(make_user("odd@example.com", role="Odd role", committees=["WIC"]))
    assert not set(TOOLS) & {tool["name"] for tool in server.list_tools()}
    for name, arguments in (
        ("list_storage_entries", {}),
        ("get_storage_entry", {"id": wic_entry.pk}),
        ("list_stored_items", {}),
    ):
        error = call_refused(server, name, **arguments)
        assert error["code"] == "forbidden" and "You do not have permission" in error["detail"]


def test_a_role_losing_its_storage_permission_takes_effect_on_the_next_call(
    issue_key, member, wic_entry, call_refused
):
    token, secret = issue_key(member, "read")
    assert McpServer(token).call_tool("list_storage_entries", {})["isError"] is False
    role = member.role
    role.permissions = [code for code in role.permissions if not code.startswith("storage.")]
    role.save()
    reloaded, _user = account_services.authenticate_bearer(secret)
    assert call_refused(McpServer(reloaded), "list_storage_entries")["code"] == "forbidden"


# --- Committee scoping --------------------------------------------------------------------------
def test_a_member_sees_only_their_own_committees_entries_and_stored_items(
    make_server, call, make_entry, member, staff
):
    mine = make_entry(member, "Folding chair", 6, state="completed")
    theirs = make_entry(staff, "Banner", 2, committee="OSC", location="SU Room", state="completed")
    server = make_server(member)
    page = call(server, "list_storage_entries")
    assert refs(page) == [mine.reference] and page["total"] == 1
    stored = call(server, "list_stored_items")
    assert [row["name"] for row in stored["items"]] == ["Folding chair"] and stored["total"] == 1
    assert theirs.reference not in str(page)


@pytest.mark.parametrize("who", ["staff", "viewer", "admin"])
def test_people_who_may_view_all_see_every_committees_storage(
    who, make_server, call, wic_entry, osc_entry, staff, viewer, admin
):
    server = make_server({"staff": staff, "viewer": viewer, "admin": admin}[who], "read")
    assert set(refs(call(server, "list_storage_entries"))) == {
        wic_entry.reference,
        osc_entry.reference,
    }


def test_a_member_cannot_open_another_committees_entry_by_id_or_by_reference(
    make_server, call_refused, osc_entry, member
):
    server = make_server(member)
    for arguments in ({"id": osc_entry.pk}, {"reference": osc_entry.reference}):
        error = call_refused(server, "get_storage_entry", **arguments)
        assert error["code"] == "not_found" and osc_entry.reference not in error["detail"]


def test_a_filter_cannot_widen_the_scope(make_server, call, wic_entry, osc_entry, member):
    osc = Committee.objects.get(name="OSC")
    server = make_server(member)
    assert call(server, "list_storage_entries", committee_id=osc.pk)["total"] == 0
    assert call(server, "list_storage_entries", q="Banner")["total"] == 0
    assert call(server, "list_stored_items", committee_id=osc.pk)["total"] == 0


# --- Parity with the REST API -------------------------------------------------------------------
@pytest.mark.parametrize("who", ["member", "staff", "viewer"])
def test_entry_rows_equal_the_rest_rows_for_the_same_person(
    who, make_server, call, make_entry, member, staff, viewer, api_client
):
    make_entry(member, "Folding chair", 6, state="completed", remove_by=None)
    make_entry(member, "Poster boards", 10, state="approved")
    make_entry(staff, "Banner", 2, committee="OSC", location="SU Room")
    user = {"member": member, "staff": staff, "viewer": viewer}[who]
    rest = api_client(user).get("/api/v1/storage/entries/").json()["results"]
    got = call(make_server(user, "read_write"), "list_storage_entries")
    assert [row["id"] for row in got["items"]] == [row["id"] for row in rest]
    for mine, theirs in zip(got["items"], rest, strict=True):
        assert set(mine) == set(storage_tools.LIST_FIELDS)
        for name in mine:
            assert mine[name] == theirs[name], name


@pytest.mark.parametrize("who", ["member", "staff"])
def test_get_storage_entry_equals_the_rest_detail_for_the_same_person(
    who, make_server, call, make_entry, member, staff, api_client
):
    entry = make_entry(member, "Folding chair", 6, state="completed", contact_email="a@example.com")
    user = {"member": member, "staff": staff}[who]
    rest = api_client(user).get(f"/api/v1/storage/entries/{entry.pk}/").json()
    got = call(make_server(user, "read_write"), "get_storage_entry", id=entry.pk)
    assert set(got) == set(storage_tools.DETAIL_FIELDS)
    for name, value in got.items():
        assert value == rest[name], name
    assert "updated_at" not in got


@pytest.mark.parametrize("who", ["member", "staff", "viewer"])
def test_stored_items_equal_the_rest_rows_for_the_same_person(
    who, make_server, call, make_entry, member, staff, viewer, api_client
):
    make_entry(member, "Folding chair", 6, state="completed")
    make_entry(member, "Poster boards", 3, location="SU Room", state="completed")
    make_entry(staff, "Banner", 2, committee="OSC", location="SU Room", state="completed")
    user = {"member": member, "staff": staff, "viewer": viewer}[who]
    rest = api_client(user).get("/api/v1/storage/items/").json()
    got = call(make_server(user), "list_stored_items")
    assert got["items"] == rest and got["total"] == len(rest) >= 1


def test_the_default_order_is_newest_first_like_the_rest_api(
    make_server, call, make_entry, member, api_client
):
    made = [make_entry(member, f"Item {n}", 1) for n in range(3)]
    rest = api_client(member).get("/api/v1/storage/entries/").json()["results"]
    got = call(make_server(member), "list_storage_entries")
    assert refs(got) == [row["reference"] for row in rest]
    assert refs(got) == [entry.reference for entry in reversed(made)]


# --- Looking an entry up ------------------------------------------------------------------------
@pytest.mark.parametrize("spelling", ["ST-{n:05d}", "st-{n:05d}", "ST-{n}", "ST {n:05d}"])
def test_an_entry_can_be_found_by_reference_however_it_is_written(
    spelling, make_server, call, wic_entry, member
):
    got = call(make_server(member), "get_storage_entry", reference=spelling.format(n=wic_entry.pk))
    assert got["id"] == wic_entry.pk


def test_exactly_one_of_id_and_reference_is_needed(make_server, call_refused, wic_entry, member):
    server = make_server(member)
    for arguments in ({}, {"id": wic_entry.pk, "reference": wic_entry.reference}):
        error = call_refused(server, "get_storage_entry", **arguments)
        assert error["code"] == "invalid" and "exactly one of id or reference" in error["detail"]


@pytest.mark.parametrize("reference", ["LN-00001", "ST-", "ST-abc", "ST-00001x", "1"])
def test_something_that_is_not_a_storage_reference_is_said_so(
    reference, make_server, call_refused, wic_entry, member
):
    error = call_refused(make_server(member), "get_storage_entry", reference=reference)
    assert error["code"] == "invalid" and "ST-00001" in error["detail"]


def test_an_entry_that_does_not_exist_is_not_found(make_server, call_refused, member):
    server = make_server(member)
    assert call_refused(server, "get_storage_entry", id=424242)["code"] == "not_found"
    assert call_refused(server, "get_storage_entry", reference="ST-99999")["code"] == "not_found"
    assert (
        call_refused(server, "get_storage_entry", reference="ST-" + "9" * 12)["code"] == "not_found"
    )


@pytest.mark.parametrize("arguments", [{"id": 0}, {"id": "3"}, {"id": 2**40}, {"reference": ""}])
def test_get_storage_entry_arguments_outside_the_schema_are_refused(arguments, make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("get_storage_entry", arguments)
    assert caught.value.code == INVALID_PARAMS


# --- Filters ------------------------------------------------------------------------------------
@pytest.fixture
def every_state(make_entry, member, staff):
    entries = {
        state: make_entry(member, f"Item {state}", 1, state=state)
        for state in ("requested", "approved", "completed", "rejected", "cancelled")
    }
    entries["took_out"] = make_entry(
        staff, "Item completed", 1, direction="took_out", state="completed"
    )
    return entries


def test_the_fixture_has_every_state(every_state):
    assert {entry.status for entry in every_state.values()} == set(StorageStatus.values)


def test_filter_by_one_status_or_several(every_state, make_server, call, staff):
    server = make_server(staff)
    assert refs(call(server, "list_storage_entries", status=["rejected"])) == [
        every_state["rejected"].reference
    ]
    got = refs(call(server, "list_storage_entries", status=["requested", "approved"]))
    assert set(got) == {every_state["requested"].reference, every_state["approved"].reference}


def test_open_only_is_what_is_still_waiting(every_state, make_server, call, staff):
    got = set(refs(call(make_server(staff), "list_storage_entries", open_only=True)))
    assert got == {every_state["requested"].reference, every_state["approved"].reference}
    # false is "no filter", not "only the finished ones"
    assert call(make_server(staff), "list_storage_entries", open_only=False)["total"] == 6


def test_filter_by_direction(every_state, make_server, call, staff):
    server = make_server(staff)
    assert refs(call(server, "list_storage_entries", direction="took_out")) == [
        every_state["took_out"].reference
    ]
    assert call(server, "list_storage_entries", direction="put_in")["total"] == 5


def test_filter_by_committee_and_by_location(make_entry, make_server, call, member, staff):
    chairs = make_entry(member, "Folding chair", 4, location="Athena")
    boards = make_entry(member, "Poster boards", 4, location="SU Room")
    banner = make_entry(staff, "Banner", 2, committee="OSC", location="Athena")
    server = make_server(staff)
    wic = Committee.objects.get(name="WIC")
    athena = Location.objects.get(name="Athena")
    assert set(refs(call(server, "list_storage_entries", committee_id=wic.pk))) == {
        chairs.reference,
        boards.reference,
    }
    assert set(refs(call(server, "list_storage_entries", location_id=athena.pk))) == {
        chairs.reference,
        banner.reference,
    }
    assert refs(
        call(server, "list_storage_entries", location_id=athena.pk, committee_id=wic.pk)
    ) == [chairs.reference]


def test_search_words_match_the_name_the_contact_the_committee_and_the_notes(
    make_entry, make_server, call, member, staff
):
    a = make_entry(member, "Folding chair", 4, contact_name="Priya Nair", remarks="Camp leftovers")
    b = make_entry(staff, "Banner", 2, committee="OSC", location="SU Room")
    server = make_server(staff)
    assert refs(call(server, "list_storage_entries", q="chair")) == [a.reference]
    assert refs(call(server, "list_storage_entries", q="priya")) == [a.reference]
    assert refs(call(server, "list_storage_entries", q="leftovers")) == [a.reference]
    assert refs(call(server, "list_storage_entries", q="OSC")) == [b.reference]
    assert refs(call(server, "list_storage_entries", q="chair banner")) == []


def test_a_committee_or_location_that_does_not_exist_is_a_clear_failure(
    make_server, call_refused, staff
):
    server = make_server(staff)
    assert "committee" in call_refused(server, "list_storage_entries", committee_id=99999)["detail"]
    assert "location" in call_refused(server, "list_storage_entries", location_id=99999)["detail"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"status": []},
        {"status": "requested"},
        {"status": ["completed", "completed"]},
        {"status": ["nonsense"]},
        {"direction": "sideways"},
        {"direction": ["put_in"]},
        {"open_only": 1},
        {"q": ""},
        {"limit": 51},
        {"page": 0},
        {"committee": 3},
    ],
)
def test_list_arguments_outside_the_schema_are_refused(arguments, make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("list_storage_entries", arguments)
    assert caught.value.code == INVALID_PARAMS


def test_the_enums_are_the_models_lists():
    properties = registry.get("list_storage_entries").input_schema["properties"]
    assert properties["status"]["items"]["enum"] == list(StorageStatus.values)
    assert properties["direction"]["enum"] == ["put_in", "took_out"]


# --- What is stored -----------------------------------------------------------------------------
def test_stored_items_count_only_completed_entries_and_net_out_the_take_outs(
    make_entry, make_server, call, member, staff
):
    make_entry(member, "Folding chair", 10, state="completed")
    make_entry(member, "Folding chair", 4, direction="took_out", state="completed")
    make_entry(member, "Folding chair", 99, state="approved")  # not done: counts for nothing
    make_entry(member, "Banner", 3, state="completed")
    make_entry(member, "Banner", 3, direction="took_out", state="completed")  # all taken back out
    rows = call(make_server(member), "list_stored_items")["items"]
    assert [(row["name"], row["stored_qty"]) for row in rows] == [("Folding chair", 6)]
    assert set(rows[0]) == {
        "committee",
        "committee_name",
        "location",
        "location_name",
        "name",
        "stored_qty",
        "last_put_in",
    }


def test_the_same_name_in_another_case_is_one_item(make_entry, make_server, call, member):
    make_entry(member, "Folding chair", 2, state="completed")
    make_entry(member, "folding CHAIR", 3, state="completed")
    rows = call(make_server(member), "list_stored_items")["items"]
    assert [(row["name"].lower(), row["stored_qty"]) for row in rows] == [("folding chair", 5)]


def test_stored_items_filter_by_committee_location_and_name(
    make_entry, make_server, call, member, staff
):
    make_entry(member, "Folding chair", 2, location="Athena", state="completed")
    make_entry(member, "Poster boards", 3, location="SU Room", state="completed")
    make_entry(staff, "Banner", 2, committee="OSC", location="Athena", state="completed")
    server = make_server(staff)
    wic = Committee.objects.get(name="WIC")
    athena = Location.objects.get(name="Athena")

    def names(**arguments):
        return [row["name"] for row in call(server, "list_stored_items", **arguments)["items"]]

    assert names() == ["Banner", "Folding chair", "Poster boards"]  # by committee, location, name
    assert names(committee_id=wic.pk) == ["Folding chair", "Poster boards"]
    assert names(location_id=athena.pk) == ["Banner", "Folding chair"]
    assert names(q="board") == ["Poster boards"]
    assert names(committee_id=wic.pk, location_id=athena.pk, q="chair") == ["Folding chair"]
    assert names(q="nothing like this") == []


def test_stored_items_page_through_the_list(make_entry, make_server, call, member):
    for number in range(7):
        make_entry(member, f"Item {number}", 1, state="completed")
    server = make_server(member)
    seen = []
    for number in (1, 2, 3, 4):
        page = call(server, "list_stored_items", limit=3, page=number)
        assert page["total"] == 7 and page["has_more"] is (number < 3)
        seen += [row["name"] for row in page["items"]]
    assert seen == [f"Item {number}" for number in range(7)]


def test_the_last_put_in_is_the_day_it_went_in(make_entry, make_server, call, member, today):
    make_entry(member, "Folding chair", 2, state="completed")
    row = call(make_server(member), "list_stored_items")["items"][0]
    assert row["last_put_in"] == today.isoformat()


# --- Paging and trimming ------------------------------------------------------------------------
def test_paging_walks_every_entry_once(make_entry, make_server, call, member):
    made = [make_entry(member, f"Item {n}", 1) for n in range(7)]
    server = make_server(member)
    seen = []
    for number in (1, 2, 3, 4):
        page = call(server, "list_storage_entries", limit=3, page=number)
        assert page["total"] == 7 and page["has_more"] is (number < 3)
        seen += refs(page)
    assert seen == [entry.reference for entry in reversed(made)]


def test_the_default_page_is_twenty_and_fifty_rows_fit_the_size_bound(
    make_entry, make_server, call, member
):
    for number in range(52):
        make_entry(
            member, f"Item {number} " + "N" * 100, 1, contact_name="C" * 120, remarks="R" * 400
        )
    server = make_server(member)
    default = call(server, "list_storage_entries")
    assert len(default["items"]) == 20 and default["limit"] == 20 and default["has_more"]
    biggest = call(server, "list_storage_entries", limit=50)  # `call` also checks the 64 KB bound
    assert len(biggest["items"]) == 50 and biggest["total"] == 52


def test_a_row_is_a_summary_and_the_single_entry_is_complete(make_entry, make_server, call, member):
    entry = make_entry(
        member, "Folding chair", 6, remarks="R" * 500, contact_email="wendy.contact@example.com"
    )
    server = make_server(member)
    row = call(server, "list_storage_entries")["items"][0]
    assert len(row["remarks"]) == 200 and row["remarks"].endswith("…")
    for left_out in ("contact_email", "decision_note", "decided_by_name", "completed_at"):
        assert left_out not in row
    detail = call(server, "get_storage_entry", id=entry.pk)
    assert detail["remarks"] == "R" * 500 and detail["contact_email"] == "wendy.contact@example.com"


def test_a_put_in_past_its_removal_date_says_so(make_entry, make_server, call, member, today):
    entry = make_entry(
        member, "Folding chair", 2, state="completed", remove_by=today + timedelta(days=5)
    )
    StorageEntry.objects.filter(pk=entry.pk).update(remove_by=today - timedelta(days=4))
    row = call(make_server(member), "get_storage_entry", id=entry.pk)
    assert row["remove_by"] == (today - timedelta(days=4)).isoformat()
    assert row["days_past_removal"] == 4


# --- The actions flags --------------------------------------------------------------------------
def test_the_actions_say_what_this_key_may_do(make_entry, make_server, call, member, staff):
    entry = make_entry(member, "Folding chair", 2)
    as_staff = call(make_server(staff, "read_write"), "get_storage_entry", id=entry.pk)["actions"]
    as_member = call(make_server(member, "read_write"), "get_storage_entry", id=entry.pk)["actions"]
    assert as_staff == {
        "approve": True,
        "reject": True,
        "complete": True,
        "cancel": True,
        "edit": True,
    }
    assert as_member == {
        "approve": False,
        "reject": False,
        "complete": False,
        "cancel": True,
        "edit": True,
    }


@pytest.mark.parametrize("who", ["member", "staff", "admin"])
def test_a_read_only_key_is_told_it_can_do_nothing(
    who, make_entry, make_server, call, member, staff, admin
):
    entry = make_entry(member, "Folding chair", 2)
    server = make_server({"member": member, "staff": staff, "admin": admin}[who], "read")
    assert not any(call(server, "list_storage_entries")["items"][0]["actions"].values())
    assert not any(call(server, "get_storage_entry", id=entry.pk)["actions"].values())


def test_a_rejected_entry_shows_the_reason(make_entry, make_server, call, member):
    entry = make_entry(member, "Folding chair", 2, state="rejected")
    got = call(make_server(member), "get_storage_entry", id=entry.pk)
    assert got["status"] == "rejected" and got["decision_note"] == "No room"
    assert got["decided_by_name"] == "staff"


def test_a_completed_entry_shows_who_completed_it_and_when(make_entry, make_server, call, member):
    entry = make_entry(member, "Folding chair", 2, state="completed")
    got = call(make_server(member), "get_storage_entry", id=entry.pk)
    assert got["status"] == "completed" and got["completed_by_name"] == "staff"
    assert got["completed_at"] and got["date"]


# --- Read-only keys, and reading changes nothing -------------------------------------------------
def test_a_read_only_key_reads_what_a_read_and_act_key_does_apart_from_the_actions(
    make_entry, make_server, call, member
):
    make_entry(member, "Folding chair", 2, state="completed")

    def without_actions(page):
        return [{k: v for k, v in row.items() if k != "actions"} for row in page["items"]]

    read = call(make_server(member, "read"), "list_storage_entries")
    read_write = call(make_server(member, "read_write"), "list_storage_entries")
    assert without_actions(read) == without_actions(read_write) and read["total"] == 1
    assert call(make_server(member, "read"), "list_stored_items") == call(
        make_server(member, "read_write"), "list_stored_items"
    )


def test_reading_changes_nothing(make_server, call, wic_entry, member):
    server = make_server(member)  # making the key is itself audited, so count after it
    before = (AuditEntry.objects.count(), StorageEntry.objects.count(), wic_entry.status)
    call(server, "list_storage_entries")
    call(server, "get_storage_entry", id=wic_entry.pk)
    call(server, "list_stored_items")
    wic_entry.refresh_from_db()
    assert (AuditEntry.objects.count(), StorageEntry.objects.count(), wic_entry.status) == before
