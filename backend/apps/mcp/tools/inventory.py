"""The union's equipment: what exists, where it is kept and how many can still be borrowed."""

from typing import Any

from django.shortcuts import get_object_or_404

from apps.inventory.api import (
    ItemDetailSerializer,
    ItemFilter,
    ItemSerializer,
    ItemViewSet,
    item_queryset,
)
from apps.mcp import results
from apps.mcp.registry import ToolContext, tool

from .support import (
    as_int,
    clipped,
    filtered,
    flag_property,
    id_property,
    object_schema,
    pick,
    searched,
    serializer_context,
    text_property,
)

STOCK_NUMBERS = (
    "owned_qty is how many the union owns and damaged_qty how many of those are broken. on_loan is "
    "how many are away right now, reserved how many are promised to approved loans that have not "
    "been handed over yet, in_room how many usable ones are in the store room (owned - on_loan - "
    "damaged), and available how many can still be promised to someone (in_room - reserved)."
)

# What a list row carries. The cover photo's address is left out: it needs a signed-in browser, and
# this server returns no image bytes. `created_at` and `updated_at` say nothing an assistant needs.
LIST_FIELDS = (
    "id",
    "name",
    "owner",
    "owner_name",
    "location",
    "location_name",
    "owned_qty",
    "damaged_qty",
    "on_loan",
    "reserved",
    "in_room",
    "available",
    "is_active",
    "image_count",
    "remarks",
)
DETAIL_FIELDS = (*LIST_FIELDS, "created_at", "updated_at")


@tool(
    name="search_inventory",
    title="Search the equipment list",
    description=(
        "Lists the equipment the union owns, a page at a time, with how many of each can still be "
        "borrowed. Use it to find an item and its id before requesting a loan, or to answer "
        "'do we have enough of X'. Filter by words in the name or notes, by the owning committee, "
        f"by where it is kept, or to items with something still available. {STOCK_NUMBERS} "
        "Retired items are left out unless include_retired is true. Long notes are shortened here; "
        "get_item returns one item in full."
    ),
    input_schema=object_schema(
        {
            "q": text_property("Words to look for in the item's name or notes."),
            "owner_committee_id": id_property(
                "Only equipment owned by this committee (an id from list_committees)."
            ),
            "location_id": id_property(
                "Only equipment kept at this location (an id from list_locations)."
            ),
            "only_available": flag_property(
                "Only items with at least one still available to promise."
            ),
            "include_retired": flag_property(
                "Also list retired items (no longer lent out, but their history is kept)."
            ),
            **results.paging_properties(),
        }
    ),
    permissions=("inventory.view",),
)
def search_inventory(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    items = filtered(
        ItemFilter,
        item_queryset(),
        {
            "owner": as_int(arguments.get("owner_committee_id")),
            "location": as_int(arguments.get("location_id")),
            "in_stock": True if arguments.get("only_available") else None,
            "is_active": None if arguments.get("include_retired") else True,
        },
    )
    items = searched(items, ItemViewSet, arguments.get("q"))
    context = serializer_context(ctx)

    def row(item) -> dict[str, Any]:
        return clipped(pick(ItemSerializer(item, context=context).data, LIST_FIELDS), "remarks")

    return results.paginate(items, arguments, row)


@tool(
    name="get_item",
    title="Get one item of equipment",
    description=(
        "Returns one item of equipment in full: its stock numbers, where it is kept, who owns it, "
        "its notes and its photos' captions (the photos themselves are not available here). "
        f"{STOCK_NUMBERS} Retired items can be looked up too (is_active is then false)."
    ),
    input_schema=object_schema(
        {"id": id_property("The item's number, as shown in the `id` field of search_inventory.")},
        required=["id"],
    ),
    permissions=("inventory.view",),
)
def get_item(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    item = get_object_or_404(item_queryset(), pk=int(arguments["id"]))
    data = ItemDetailSerializer(item, context=serializer_context(ctx)).data
    return {
        **pick(data, DETAIL_FIELDS),
        # The REST payload's photo addresses need a signed-in browser, so an assistant gets only
        # what it can use: how many photos there are, which is the cover, and what they say.
        "photos": [
            {"is_cover": photo["position"] == 0, "caption": photo["caption"]}
            for photo in data["images"]
        ],
    }
