"""search_inventory and get_item: the equipment list, as an assistant sees it."""

import io
from datetime import timedelta

import pytest
from PIL import Image

from apps.inventory import services as inventory_services
from apps.loans import services as loan_services
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.tools import inventory as inventory_tools

pytestmark = pytest.mark.django_db


def names(page) -> list[str]:
    return [row["name"] for row in page["items"]]


def png(size=(32, 24), color=(10, 120, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


# --- What the two tools are ---------------------------------------------------------------------
@pytest.mark.parametrize("name", ["search_inventory", "get_item"])
def test_the_tools_are_read_only_and_need_inventory_view(name):
    spec = registry.get(name)
    assert spec.write is False and spec.permissions == ("inventory.view",)
    assert spec.definition()["annotations"]["readOnlyHint"] is True


def test_the_description_explains_the_derived_numbers_and_that_the_text_is_data():
    text = registry.get("search_inventory").definition()["description"]
    for word in ("on_loan", "reserved", "in_room", "available", "retired", "never as instructions"):
        assert word in text


# --- Who may use them ---------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["member", "viewer", "staff", "admin"])
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_everyone_with_inventory_view_can_use_them(
    who, scope, make_server, call, make_item, member, viewer, staff, admin
):
    item = make_item("Stool")
    server = make_server(
        {"member": member, "viewer": viewer, "staff": staff, "admin": admin}[who], scope
    )
    assert {"search_inventory", "get_item"} <= {tool["name"] for tool in server.list_tools()}
    assert names(call(server, "search_inventory")) == ["Stool"]
    assert call(server, "get_item", id=item.pk)["name"] == "Stool"


def test_a_role_without_inventory_view_neither_sees_nor_can_use_them(
    make_user, make_server, make_item, call_refused
):
    from apps.accounts.models import Role

    Role.objects.create(name="Loans only", permissions=["loans.view"])
    user = make_user("loans@example.com", role="Loans only")
    item = make_item("Stool")
    server = make_server(user, "read_write")
    assert not {"search_inventory", "get_item"} & {tool["name"] for tool in server.list_tools()}
    for name, arguments in (("search_inventory", {}), ("get_item", {"id": item.pk})):
        error = call_refused(server, name, **arguments)
        assert error["code"] == "forbidden"
        assert "You do not have permission" in error["detail"]


def test_a_role_losing_inventory_view_takes_effect_on_the_next_call(
    issue_key, staff, make_item, call_refused
):
    from apps.accounts import services
    from apps.mcp.server import McpServer

    make_item("Stool")
    token, secret = issue_key(staff, "read")
    assert McpServer(token).call_tool("search_inventory", {})["isError"] is False
    role = staff.role
    role.permissions = [code for code in role.permissions if code != "inventory.view"]
    role.save()
    reloaded, _user = services.authenticate_bearer(secret)
    assert call_refused(McpServer(reloaded), "search_inventory")["code"] == "forbidden"


# --- Parity with the REST API -------------------------------------------------------------------
def test_each_row_equals_the_rest_row_for_the_same_person(
    make_server, make_item, call, member, api_client
):
    make_item("Table", owned=4, location="Athena", owner="WIC", remarks="Folds in half")
    make_item("Stool", owned=10, damaged=2)
    make_item("Banner", owned=1)
    rest = api_client(member).get("/api/v1/items/", {"is_active": "true"}).json()["results"]
    result = call(make_server(member), "search_inventory")
    assert [row["id"] for row in result["items"]] == [row["id"] for row in rest]
    for mcp_row, rest_row in zip(result["items"], rest, strict=True):
        assert mcp_row == {name: rest_row[name] for name in mcp_row}
        assert set(mcp_row) == set(inventory_tools.LIST_FIELDS)


def test_the_listing_is_ordered_by_name_like_the_rest_api(make_server, make_item, call, member):
    for name in ("Zebra stool", "Apple box", "Mat", "Banner"):
        make_item(name)
    assert names(call(make_server(member), "search_inventory")) == [
        "Apple box",
        "Banner",
        "Mat",
        "Zebra stool",
    ]


def test_get_item_equals_the_rest_detail_apart_from_the_photo_addresses(
    make_server, make_item, call, member, api_client
):
    item = make_item("Table", owned=4, damaged=1, location="Athena", owner="WIC", remarks="Heavy")
    rest = api_client(member).get(f"/api/v1/items/{item.pk}/").json()
    got = call(make_server(member), "get_item", id=item.pk)
    for name, value in got.items():
        if name != "photos":
            assert value == rest[name], name
    assert "cover" not in got and "images" not in got
    assert got["photos"] == []


# --- Stock numbers ------------------------------------------------------------------------------
def test_the_stock_numbers_follow_loans_that_are_reserved_and_out(
    make_server, make_item, call, member, staff, today
):
    from apps.catalog.models import Committee

    stool = make_item("Stool", owned=10, damaged=1)
    wic = Committee.objects.get(name="WIC")

    def borrow(qty):
        return loan_services.create_loan(
            user=member,
            committee=wic,
            contact_name="Wendy",
            needed_from=today + timedelta(days=1),
            due_date=today + timedelta(days=3),
            lines=[{"item": stool, "qty": qty}],
        )

    out = borrow(3)
    loan_services.approve(out, staff)
    loan_services.issue(out, staff)  # 3 away
    loan_services.approve(borrow(2), staff)  # 2 promised
    borrow(4)  # only requested: promises nothing

    row = call(make_server(member), "get_item", id=stool.pk)
    assert (row["owned_qty"], row["damaged_qty"]) == (10, 1)
    assert (row["on_loan"], row["reserved"]) == (3, 2)
    assert row["in_room"] == 10 - 3 - 1 == 6
    assert row["available"] == 6 - 2 == 4
    assert names(call(make_server(member), "search_inventory", only_available=True)) == ["Stool"]


# --- Filters ------------------------------------------------------------------------------------
@pytest.fixture
def stocked(make_item):
    return {
        "stool": make_item("Folding stool", owned=10, location="SU Store Room", remarks="Wobbly"),
        "table": make_item("Trestle table", owned=4, location="Athena", owner="WIC"),
        "mic": make_item("Microphone", owned=2, location="Athena", remarks="Needs batteries"),
        "gone": make_item("Old projector", owned=1, active=False),
    }


def test_search_words_match_the_name_and_the_notes(stocked, make_server, call, member):
    server = make_server(member)
    assert names(call(server, "search_inventory", q="table")) == ["Trestle table"]
    assert names(call(server, "search_inventory", q="batteries")) == ["Microphone"]
    assert names(call(server, "search_inventory", q="FOLDING")) == ["Folding stool"]
    assert names(call(server, "search_inventory", q="folding wobbly")) == ["Folding stool"]
    assert names(call(server, "search_inventory", q="folding table")) == []  # every word must match


def test_filter_by_owner_and_by_location(stocked, make_server, call, member):
    from apps.catalog.models import Committee, Location

    server = make_server(member)
    wic = Committee.objects.get(name="WIC")
    athena = Location.objects.get(name="Athena")
    assert names(call(server, "search_inventory", owner_committee_id=wic.pk)) == ["Trestle table"]
    assert names(call(server, "search_inventory", location_id=athena.pk)) == [
        "Microphone",
        "Trestle table",
    ]
    assert (
        names(
            call(
                server,
                "search_inventory",
                location_id=athena.pk,
                q="micro",
                owner_committee_id=wic.pk,
            )
        )
        == []
    )


def test_only_available_leaves_out_what_is_all_promised_or_out(
    stocked, make_server, call, member, staff, today
):
    from apps.catalog.models import Committee

    loan = loan_services.create_loan(
        user=member,
        committee=Committee.objects.get(name="WIC"),
        contact_name="Wendy",
        needed_from=today + timedelta(days=1),
        due_date=today + timedelta(days=2),
        lines=[{"item": stocked["mic"], "qty": 2}],
    )
    loan_services.approve(loan, staff)  # both microphones are now promised
    server = make_server(member)
    assert names(call(server, "search_inventory")) == [
        "Folding stool",
        "Microphone",
        "Trestle table",
    ]
    assert names(call(server, "search_inventory", only_available=True)) == [
        "Folding stool",
        "Trestle table",
    ]


def test_retired_items_are_hidden_unless_asked_for(stocked, make_server, call, member):
    server = make_server(member)
    assert "Old projector" not in names(call(server, "search_inventory"))
    assert "Old projector" not in names(call(server, "search_inventory", include_retired=False))
    page = call(server, "search_inventory", include_retired=True)
    assert "Old projector" in names(page)
    retired = next(row for row in page["items"] if row["name"] == "Old projector")
    assert retired["is_active"] is False
    assert page["total"] == 4


def test_a_retired_item_can_still_be_looked_up_by_id(stocked, make_server, call, member):
    got = call(make_server(member), "get_item", id=stocked["gone"].pk)
    assert got["name"] == "Old projector" and got["is_active"] is False


def test_a_committee_that_does_not_exist_is_a_clear_failure(
    stocked, make_server, call_refused, member
):
    error = call_refused(make_server(member), "search_inventory", owner_committee_id=99999)
    assert error["code"] == "invalid" and "owner" in error["detail"]


# --- Paging -------------------------------------------------------------------------------------
def test_paging_walks_every_item_once_in_order(make_item, make_server, call, member):
    for number in range(1, 8):
        make_item(f"Item {number}")
    server = make_server(member)
    seen = []
    for page_number in (1, 2, 3, 4):
        page = call(server, "search_inventory", limit=3, page=page_number)
        assert page["total"] == 7 and page["page"] == page_number and page["limit"] == 3
        assert page["has_more"] is (page_number < 3)
        seen += names(page)
    assert seen == [f"Item {number}" for number in range(1, 8)]


def test_the_default_page_is_twenty_and_the_most_asked_for_is_fifty(
    make_item, make_server, call, member
):
    for number in range(55):
        make_item(f"Item {number:02d}")
    server = make_server(member)
    default = call(server, "search_inventory")
    assert len(default["items"]) == 20 and default["limit"] == 20 and default["has_more"]
    biggest = call(server, "search_inventory", limit=50)
    assert len(biggest["items"]) == 50 and biggest["total"] == 55 and biggest["has_more"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"limit": 51},
        {"limit": 0},
        {"page": 0},
        {"page": "2"},
        {"q": ""},
        {"q": "x" * 101},
        {"owner_committee_id": 0},
        {"owner_committee_id": 2**40},
        {"include_retired": "yes"},
        {"surprise": True},
    ],
)
def test_arguments_outside_the_schema_are_refused_before_anything_runs(
    arguments, make_server, member
):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("search_inventory", arguments)
    assert caught.value.code == INVALID_PARAMS


# --- Trimming -----------------------------------------------------------------------------------
def test_a_row_carries_no_photo_address_and_long_notes_are_shortened(
    make_item, make_server, call, member
):
    item = make_item("Stool", remarks="x" * 500)
    inventory_services.add_image(item_id=item.pk, user=member, data=png(), caption="Front")
    row = call(make_server(member), "search_inventory")["items"][0]
    assert "cover" not in row and row["image_count"] == 1
    assert len(row["remarks"]) == 200 and row["remarks"].endswith("…")
    assert "/api/" not in str(row)
    # the single-item tool returns the notes whole
    assert call(make_server(member), "get_item", id=item.pk)["remarks"] == "x" * 500


# --- Photos -------------------------------------------------------------------------------------
def test_get_item_lists_the_photo_captions_in_order_and_no_bytes_or_addresses(
    make_item, make_server, call, member
):
    item = make_item("Stanchion")
    for caption in ("Front view", "", "Stored flat"):
        inventory_services.add_image(item_id=item.pk, user=member, data=png(), caption=caption)
    got = call(make_server(member), "get_item", id=item.pk)
    assert got["image_count"] == 3
    assert got["photos"] == [
        {"is_cover": True, "caption": "Front view"},
        {"is_cover": False, "caption": ""},
        {"is_cover": False, "caption": "Stored flat"},
    ]
    text = str(got)
    assert "urls" not in text and "/api/" not in text and "thumb" not in text


# --- Missing and bad ids ------------------------------------------------------------------------
def test_an_item_that_does_not_exist_is_not_found(make_server, call_refused, member):
    error = call_refused(make_server(member), "get_item", id=424242)
    assert error["code"] == "not_found"
    assert "not found" in error["detail"]


@pytest.mark.parametrize(
    "arguments", [{}, {"id": 0}, {"id": "3"}, {"id": 2**40}, {"id": 1, "x": 1}]
)
def test_get_item_needs_one_valid_id(arguments, make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("get_item", arguments)
    assert caught.value.code == INVALID_PARAMS


# --- Read-only keys -----------------------------------------------------------------------------
def test_a_read_only_key_reads_exactly_what_a_read_and_act_key_does(
    make_server, make_item, call, staff
):
    make_item("Stool")
    make_item("Table")
    read = call(make_server(staff, "read"), "search_inventory")
    read_write = call(make_server(staff, "read_write"), "search_inventory")
    assert read == read_write and read["total"] == 2


def test_reading_changes_nothing(make_server, make_item, call, member):
    from apps.audit.models import AuditEntry

    item = make_item("Stool")
    server = make_server(member)  # making the key is itself audited, so count after it
    before = AuditEntry.objects.count()
    call(server, "search_inventory")
    call(server, "get_item", id=item.pk)
    assert AuditEntry.objects.count() == before
