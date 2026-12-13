"""list_committees, list_locations and list_conditions: the reference lists."""

import pytest

from apps.catalog.models import Committee, Condition, Location
from apps.catalog.seed import COMMITTEES
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError

pytestmark = pytest.mark.django_db

TOOLS = {
    "list_committees": ("committees", Committee),
    "list_locations": ("locations", Location),
    "list_conditions": ("conditions", Condition),
}


@pytest.mark.parametrize("name", TOOLS)
def test_the_lists_are_read_only_and_open_to_every_key(name):
    spec = registry.get(name)
    assert spec.write is False and spec.permissions == registry.ANY
    assert spec.definition()["annotations"]["readOnlyHint"] is True


@pytest.mark.parametrize("name", TOOLS)
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_even_a_role_with_no_permissions_can_read_them(name, scope, nobody, make_server, call):
    server = make_server(nobody, scope)
    assert name in {tool["name"] for tool in server.list_tools()}
    assert call(server, name)["total"] > 0


@pytest.mark.parametrize(
    ("name", "rest_path"),
    [
        ("list_committees", "/api/v1/committees/"),
        ("list_locations", "/api/v1/locations/"),
        ("list_conditions", "/api/v1/conditions/"),
    ],
)
def test_each_row_equals_the_rest_row(name, rest_path, member, make_server, call, api_client):
    rest = api_client(member).get(rest_path, {"is_active": "true"}).json()
    got = call(make_server(member), name)
    assert got["items"] == rest
    assert got["total"] == len(rest) and got["has_more"] is False


def test_the_seeded_lists_come_back_whole_in_one_page(member, make_server, call):
    server = make_server(member)
    committees = call(server, "list_committees")
    seeded = len(COMMITTEES)
    assert committees["limit"] == 50 and committees["total"] == Committee.objects.count() == seeded
    assert len(committees["items"]) == seeded and committees["has_more"] is False
    assert [row["name"] for row in committees["items"]] == sorted(
        row["name"] for row in committees["items"]
    )
    assert any(row["is_operations"] and row["name"] == "OSC" for row in committees["items"])
    assert sum(row["is_default_owner"] for row in committees["items"]) == 1


def test_a_committee_row_carries_its_full_name_and_division(member, make_server, call):
    """An assistant is asked for "the Operations Support Committee", and only the id will do."""
    rows = {row["name"]: row for row in call(make_server(member), "list_committees")["items"]}
    assert rows["OSC"]["full_name"] == "Operations Support Committee"
    assert rows["OSC"]["division"] == "secretariat"
    assert rows["STUDENTS UNION"]["division"] == ""
    description = registry.get("list_committees").description
    assert "full_name" in description and "division" in description


def test_conditions_say_what_they_do_to_the_stock_and_come_in_the_lists_order(
    member, make_server, call
):
    rows = call(make_server(member), "list_conditions")["items"]
    assert [(row["name"], row["stock_effect"]) for row in rows] == [
        ("Good", "none"),
        ("Minor damage", "none"),
        ("Damaged", "damaged"),
        ("Missing parts", "damaged"),
        ("Lost", "lost"),
    ]
    assert "stock_effect" in registry.get("list_conditions").description


@pytest.mark.parametrize("name", TOOLS)
def test_switched_off_rows_are_hidden_unless_asked_for(name, member, make_server, call):
    _, model = TOOLS[name]
    switched_off = model.objects.first()
    switched_off.is_active = False
    switched_off.save()
    server = make_server(member)

    shown = call(server, name)
    assert switched_off.pk not in [row["id"] for row in shown["items"]]
    assert shown["total"] == model.objects.count() - 1
    assert all(row["is_active"] for row in shown["items"])

    everything = call(server, name, include_inactive=True)
    assert switched_off.pk in [row["id"] for row in everything["items"]]
    assert everything["total"] == model.objects.count()


def test_a_list_can_be_paged_like_any_other(member, make_server, call):
    server = make_server(member)
    first = call(server, "list_committees", limit=5)
    second = call(server, "list_committees", limit=5, page=2)
    total = Committee.objects.count()
    assert len(first["items"]) == 5 and first["has_more"] is True and first["total"] == total
    assert not {row["id"] for row in first["items"]} & {row["id"] for row in second["items"]}
    last_page = -(-total // 5)
    assert call(server, "list_committees", limit=5, page=last_page)["has_more"] is False


@pytest.mark.parametrize(
    "arguments", [{"limit": 51}, {"page": 0}, {"include_inactive": 1}, {"q": "x"}]
)
def test_arguments_outside_the_schema_are_refused(arguments, member, make_server):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("list_committees", arguments)
    assert caught.value.code == INVALID_PARAMS


def test_the_schema_advertises_the_page_size_the_tool_really_uses():
    for name in TOOLS:
        limit = registry.get(name).input_schema["properties"]["limit"]
        assert limit["default"] == 50 and limit["maximum"] == 50
