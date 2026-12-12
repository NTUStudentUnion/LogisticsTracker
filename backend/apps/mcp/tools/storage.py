"""What committees keep in the store room: the requests and records, and what is there now."""

from typing import Any

from apps.mcp import results
from apps.mcp.registry import ToolContext, tool
from apps.storage.api import (
    StorageEntryFilter,
    StorageEntrySerializer,
    StorageEntryViewSet,
    StoredItemSerializer,
    entry_queryset,
    stored_item_rows,
)
from apps.storage.models import StorageDirection, StorageStatus

from .support import (
    as_int,
    clipped,
    filtered,
    find_record,
    flag_property,
    id_property,
    lookup_properties,
    object_schema,
    pick,
    searched,
    serializer_context,
    text_property,
)

NEEDS = ("storage.view", "storage.view_all")

LIFECYCLE = (
    "An entry starts as 'requested', is then 'approved' or 'rejected', and an approved one is "
    "'completed' once the items really have gone in or out; a requested or approved entry can be "
    "'cancelled'. Only completed entries count towards what is stored. direction 'put_in' is a "
    "committee leaving items in the store room and 'took_out' is it collecting them; remove_by is "
    "when it expects to collect a put-in, and days_past_removal how many days past that date it is."
)
ACTIONS = (
    "`actions` says which steps this key can take on the entry right now (approve, reject, "
    "complete, cancel, edit); a read-only key is told none."
)

LIST_FIELDS = (
    "id",
    "reference",
    "status",
    "direction",
    "committee",
    "committee_name",
    "name",
    "qty",
    "location",
    "location_name",
    "contact_name",
    "requested_by_name",
    "remove_by",
    "days_past_removal",
    "remarks",
    "date",
    "actions",
)
# The single entry adds the contact's email, who decided and completed it and when, and the note.
DETAIL_FIELDS = (
    *LIST_FIELDS,
    "contact_email",
    "decided_by_name",
    "decided_at",
    "decision_note",
    "completed_by_name",
    "completed_at",
    "created_at",
)


@tool(
    name="list_storage_entries",
    title="List storage requests and records",
    description=(
        "Lists the storage ledger, newest first, a page at a time: requests to put items in the "
        "store room or take them out, and the records of what was done. You see your own "
        f"committees' entries, or every committee's if your role allows. {LIFECYCLE} Filter by "
        "status, committee, location, direction, or words in the item's name, the contact, the "
        "committee or the notes. Long notes are shortened; get_storage_entry returns one entry in "
        f"full. To see what is stored right now, use list_stored_items. {ACTIONS}"
    ),
    input_schema=object_schema(
        {
            "status": {
                "type": "array",
                "items": {"type": "string", "enum": [value for value, _ in StorageStatus.choices]},
                "minItems": 1,
                "maxItems": len(StorageStatus.choices),
                "uniqueItems": True,
                "description": "Only entries in any of these states.",
            },
            "direction": {
                "type": "string",
                "enum": [value for value, _ in StorageDirection.choices],
                "description": "Only items going in ('put_in') or coming out ('took_out').",
            },
            "committee_id": id_property(
                "Only this committee's entries (an id from list_committees)."
            ),
            "location_id": id_property(
                "Only entries for this location (an id from list_locations)."
            ),
            "open_only": flag_property(
                "Only entries still waiting: requested or approved but not yet done."
            ),
            "q": text_property(
                "Words to look for in the item's name, the contact's name, the committee's name "
                "or the notes."
            ),
            **results.paging_properties(),
        }
    ),
    permissions=NEEDS,
)
def list_storage_entries(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    entries = filtered(
        StorageEntryFilter,
        entry_queryset(ctx.actor),
        {
            "status": arguments.get("status"),
            "direction": arguments.get("direction"),
            "committee": as_int(arguments.get("committee_id")),
            "location": as_int(arguments.get("location_id")),
            "open": True if arguments.get("open_only") else None,
        },
    )
    entries = searched(entries, StorageEntryViewSet, arguments.get("q"))
    context = serializer_context(ctx)

    def row(entry) -> dict[str, Any]:
        data = StorageEntrySerializer(entry, context=context).data
        return clipped(pick(data, LIST_FIELDS), "remarks")

    return results.paginate(entries, arguments, row)


@tool(
    name="get_storage_entry",
    title="Get one storage request or record",
    description=(
        "Returns one storage entry in full: what is being put in or taken out, how many, where, "
        "for which committee, the contact, the expected removal date, who decided and completed "
        "it and why, and what you can do with it next. Find it by its number (`id`) or its "
        f"reference such as ST-00001. {LIFECYCLE} {ACTIONS}"
    ),
    input_schema=object_schema(lookup_properties("storage entry", "ST-00001")),
    permissions=NEEDS,
)
def get_storage_entry(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    entry = find_record(entry_queryset(ctx.actor), arguments, noun="storage entry", prefix="ST")
    data = StorageEntrySerializer(entry, context=serializer_context(ctx)).data
    return pick(data, DETAIL_FIELDS)


@tool(
    name="list_stored_items",
    title="List what is in storage",
    description=(
        "Lists what each committee currently has in the store room, one row per committee, "
        "location and item name, with how many are there (stored_qty) and when the last was put "
        "in. It is worked out from the completed put-ins and take-outs, so an item whose "
        "quantity has dropped to zero is not listed. You see your own committees' items, or "
        "every committee's if your role allows. To see the requests and records behind it, use "
        "list_storage_entries."
    ),
    input_schema=object_schema(
        {
            "committee_id": id_property(
                "Only this committee's items (an id from list_committees)."
            ),
            "location_id": id_property("Only items at this location (an id from list_locations)."),
            "q": text_property("Part of the item's name."),
            **results.paging_properties(),
        }
    ),
    permissions=NEEDS,
)
def list_stored_items(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    rows = stored_item_rows(
        ctx.actor,
        committee=as_int(arguments.get("committee_id")),
        location=as_int(arguments.get("location_id")),
        search=arguments.get("q") or "",
    )
    return results.paginate(rows, arguments, lambda row: dict(StoredItemSerializer(row).data))
