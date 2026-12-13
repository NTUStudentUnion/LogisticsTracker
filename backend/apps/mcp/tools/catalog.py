"""The reference lists: committees, locations and the conditions items come back in.

They are small and every signed-in person may read them, so these tools need no permission of their
own. They are mostly how an assistant finds the ids the other tools ask for."""

from typing import Any

from apps.catalog.api import CommitteeSerializer, ConditionSerializer, LocationSerializer
from apps.catalog.models import Committee, Condition, Location
from apps.mcp import results
from apps.mcp.registry import ANY, ToolContext, tool

from .support import flag_property, object_schema

# These lists are short enough to hand over whole, so the default page is the biggest page.
DEFAULT_LIMIT = results.MAX_LIMIT


def _list_schema(what: str) -> dict[str, Any]:
    return object_schema(
        {
            "include_inactive": flag_property(
                f"Also list {what} that have been switched off. They keep their history but "
                "cannot be chosen for anything new."
            ),
            **results.paging_properties(DEFAULT_LIMIT),
        }
    )


def _list(model, serializer, arguments: dict[str, Any]) -> dict[str, Any]:
    rows = model.objects.all()
    if not arguments.get("include_inactive"):
        rows = rows.filter(is_active=True)
    return results.paginate(
        rows.order_by(*model._meta.ordering, "id"),
        arguments,
        lambda row: serializer(row).data,
        default_limit=DEFAULT_LIMIT,
    )


@tool(
    name="list_committees",
    title="List the committees",
    description=(
        "Lists the union's committees. Committees borrow equipment, own it and keep things in "
        "storage, and the other tools ask for a committee by the id shown here. name is the short "
        "name people use (OSC) and full_name the committee's full name (Operations Support "
        "Committee; blank when none was set); division is the division it belongs to (policy, "
        "finance, student_activities, communications or secretariat; blank for the union as a "
        "whole). is_operations marks the Operations Support Committee, which runs the store "
        "room; is_default_owner marks the committee that owns union equipment by default. "
        "Switched-off committees are left out unless include_inactive is true."
    ),
    input_schema=_list_schema("committees"),
    permissions=ANY,
)
def list_committees(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    return _list(Committee, CommitteeSerializer, arguments)


@tool(
    name="list_locations",
    title="List the storage locations",
    description=(
        "Lists the places where equipment and stored items are kept, such as a store room. The "
        "other tools ask for a location by the id shown here. Switched-off locations are left out "
        "unless include_inactive is true."
    ),
    input_schema=_list_schema("locations"),
    permissions=ANY,
)
def list_locations(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    return _list(Location, LocationSerializer, arguments)


@tool(
    name="list_conditions",
    title="List the return conditions",
    description=(
        "Lists the conditions items can come back in when a loan is returned. stock_effect says "
        "what recording a return in that condition does to the stock: 'none' changes nothing, "
        "'damaged' adds to the item's damaged count, and 'lost' removes it from the quantity the "
        "union owns. Switched-off conditions are left out unless include_inactive is true."
    ),
    input_schema=_list_schema("conditions"),
    permissions=ANY,
)
def list_conditions(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    return _list(Condition, ConditionSerializer, arguments)
