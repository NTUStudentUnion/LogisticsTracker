"""What committees keep in the store room: the requests and records and what is there now, and the
steps of the workflow that move a request along (request, decide, complete, cancel).

The steps call the same `apps.storage.services` functions as the REST API, with the same arguments,
so every rule (what is stored, status, dates, emails, audit) is the service's and none is repeated
here. What a tool adds is what the REST view adds: finding the entry through the caller's committee
scope, and the check that people act only for their own committees unless they hold
`storage.manage`.
"""

from typing import Any

from django.shortcuts import get_object_or_404

from apps.catalog.models import Committee, Location
from apps.mcp import results
from apps.mcp.registry import ToolContext, tool
from apps.storage import services
from apps.storage.api import (
    REQUEST_CODES,
    StorageCreateSerializer,
    StorageEntryFilter,
    StorageEntrySerializer,
    StorageEntryViewSet,
    StoredItemSerializer,
    entry_queryset,
    stored_item_rows,
)
from apps.storage.models import StorageDirection, StorageEntry, StorageStatus

from .support import (
    CONFIRM,
    EMAILED,
    active_record,
    as_int,
    clipped,
    date_arg,
    date_property,
    email_arg,
    email_property,
    field_limit,
    filtered,
    find_record,
    flag_property,
    free_text_property,
    id_property,
    lookup_properties,
    note_property,
    object_schema,
    pick,
    qty_property,
    require_own_or_manager,
    searched,
    serializer_context,
    text_arg,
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
# This tool makes a new entry every time it is called and cannot tell a retry from a new request.
# If a call succeeded but its reply was lost, trying again would make a second one, so the model is
# told to look first.
RETRY_REQUEST = (
    "If you get no reply (a timeout, say), look with list_storage_entries before calling this "
    "again: each call creates a new request, so repeating it would send a second one."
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
    return entry_detail(ctx, find_entry(ctx, arguments))


def find_entry(ctx: ToolContext, arguments: dict[str, Any]) -> StorageEntry:
    """The entry the arguments name, found through the caller's committee scope: someone else's
    committee's entry is "not found", exactly as the REST API's 404."""
    return find_record(entry_queryset(ctx.actor), arguments, noun="storage entry", prefix="ST")


def entry_detail(ctx: ToolContext, entry: StorageEntry) -> dict[str, Any]:
    """The entry in full, as `get_storage_entry` returns it (and so as every step below hands it
    back). It is read afresh through the caller's scope, so what a service has just changed is shown
    and `actions` says what can be done next."""
    entry = get_object_or_404(entry_queryset(ctx.actor), pk=entry.pk)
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


# --- The steps of the workflow -----------------------------------------------------------------
# As in loans.py: every step needs a key with the "Read and act" scope (`write=True`) and the
# permission its REST action needs, runs in the dispatcher's savepoint, calls the service the REST
# view calls, and answers with the entry as `get_storage_entry` shows it.
MANAGE = ("storage.manage",)
ENTRY_NUMBER = (
    "Find the entry by its number (`id`) or its reference such as ST-00001; list_storage_entries "
    "and get_storage_entry show both."
)


@tool(
    name="request_storage_entry",
    title="Request to put items in storage or take them out",
    description=(
        "Asks the Operations Support Committee (OSC) to put a committee's items in the store room "
        "(direction 'put_in') or to let it take items it has stored out again ('took_out'). You "
        "may ask for your own committees; staff who hold storage.manage may ask for any. What is "
        "stored does not change until OSC has done it and the entry is completed. A take-out "
        "cannot be for more than the committee has stored under that name at that location "
        "(list_stored_items shows it; the name is matched ignoring capitals). The OSC team is told "
        "about the request and the contact is emailed an acknowledgement at the address you give, "
        "which may be outside the union, so use only an address the person gave you. Returns the "
        f"new entry in the same shape as get_storage_entry. {RETRY_REQUEST} {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            "committee_id": id_property(
                "The committee whose items they are (an id from list_committees)."
            ),
            "direction": {
                "type": "string",
                "enum": [value for value, _ in StorageDirection.choices],
                "description": "'put_in' to leave items in the store room, 'took_out' to collect "
                "items already there.",
            },
            "name": text_property(
                "What the items are, such as 'Folding chair'.",
                field_limit(StorageCreateSerializer, "name"),
            ),
            "qty": qty_property("How many."),
            "location_id": id_property(
                "Where they are or will be kept (an id from list_locations)."
            ),
            "contact_name": text_property(
                "Who brings or collects the items and answers for them.",
                field_limit(StorageCreateSerializer, "contact_name"),
            ),
            "contact_email": email_property(
                "The contact's email address, so they are emailed about it; it may be outside the "
                "union, so use only an address the person gave you. Optional."
            ),
            "remove_by": date_property(
                "For a put-in, the day the committee expects to collect the items, so OSC can "
                "remind it. Not in the past. Optional; not for a take-out."
            ),
            "remarks": free_text_property("Anything else OSC should know. Optional."),
        },
        required=["committee_id", "direction", "name", "qty", "location_id", "contact_name"],
    ),
    permissions=REQUEST_CODES,
    write=True,
)
def request_storage_entry(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    committee = active_record(Committee, arguments["committee_id"], "committee", "list_committees")
    require_own_or_manager(ctx, committee.pk, manage="storage.manage")
    location = active_record(Location, arguments["location_id"], "location", "list_locations")
    entry = services.create_entry(
        user=ctx.user,
        committee=committee,
        name=text_arg(arguments, "name", required=True),
        location=location,
        direction=arguments["direction"],
        qty=int(arguments["qty"]),
        contact_name=text_arg(arguments, "contact_name", required=True),
        contact_email=email_arg(arguments),
        remove_by=date_arg(arguments, "remove_by"),
        remarks=text_arg(arguments, "remarks"),
    )
    return entry_detail(ctx, entry)


@tool(
    name="cancel_storage_entry",
    title="Cancel a storage request",
    description=(
        "Cancels a storage entry that is still open (requested or approved). You may cancel your "
        "own committees' entries; staff who hold storage.manage may cancel any. An entry that is "
        "completed, rejected or already cancelled cannot be cancelled. If staff cancel it the "
        "requester and contact are emailed, and if the requester cancels the OSC team is told. "
        f"{ENTRY_NUMBER} Returns the entry in the same shape as get_storage_entry. {EMAILED} "
        f"{CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("storage entry", "ST-00001"),
            "reason": note_property(
                "Why it is cancelled. Optional; the requester sees it when staff cancel."
            ),
        }
    ),
    permissions=REQUEST_CODES,
    write=True,
    destructive=True,
)
def cancel_storage_entry(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    entry = find_entry(ctx, arguments)
    require_own_or_manager(ctx, entry.committee_id, manage="storage.manage")
    entry = services.cancel(
        entry,
        ctx.user,
        note=text_arg(arguments, "reason"),
        by_requester=not ctx.can("storage.manage"),
    )
    return entry_detail(ctx, entry)


@tool(
    name="approve_storage_entry",
    title="Approve a storage request",
    description=(
        "Approves a requested storage entry: OSC agrees to it. Nothing is stored or removed yet; "
        "that happens when the entry is completed with complete_storage_entry. For a take-out it "
        "fails if the committee has fewer than that many stored. The requester and contact are "
        f"emailed. Needs storage.manage. {ENTRY_NUMBER} Returns the entry in the same shape as "
        f"get_storage_entry. {EMAILED} {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("storage entry", "ST-00001"),
            "note": note_property("A message for the requester, such as when to come. Optional."),
        }
    ),
    permissions=MANAGE,
    write=True,
)
def approve_storage_entry(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    entry = find_entry(ctx, arguments)
    entry = services.approve(entry, ctx.user, note=text_arg(arguments, "note"))
    return entry_detail(ctx, entry)


@tool(
    name="reject_storage_entry",
    title="Reject a storage request",
    description=(
        "Rejects a requested storage entry and says why. Only an entry that is still 'requested' "
        "can be rejected. The requester and contact are emailed the reason. Needs "
        f"storage.manage. {ENTRY_NUMBER} Returns the entry in the same shape as "
        f"get_storage_entry. {EMAILED} {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("storage entry", "ST-00001"),
            "reason": note_property(
                "Why it is rejected. Required: the requester is emailed it.", required=True
            ),
        },
        required=["reason"],
    ),
    permissions=MANAGE,
    write=True,
    destructive=True,
)
def reject_storage_entry(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    entry = find_entry(ctx, arguments)
    entry = services.reject(entry, ctx.user, note=text_arg(arguments, "reason"))
    return entry_detail(ctx, entry)


@tool(
    name="complete_storage_entry",
    title="Record that items went into or out of storage",
    description=(
        "Records that the items really went into the store room or came out of it. This is the "
        "step that changes what is stored: a completed put-in adds to the committee's stock and "
        "a completed take-out removes from it (it fails if the committee has fewer than that "
        "many stored). It works on a requested or an approved entry (completing a requested one "
        "approves it too). The requester and contact are emailed. Needs storage.manage. "
        f"{ENTRY_NUMBER} Returns the entry in the same shape as get_storage_entry. {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("storage entry", "ST-00001"),
            "date": date_property("The day the items went in or out. Defaults to today."),
        }
    ),
    permissions=MANAGE,
    write=True,
    destructive=True,  # it changes what is stored
)
def complete_storage_entry(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    entry = find_entry(ctx, arguments)
    entry = services.complete(entry, ctx.user, date_done=date_arg(arguments, "date"))
    return entry_detail(ctx, entry)
