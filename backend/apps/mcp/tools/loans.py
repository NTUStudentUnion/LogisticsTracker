"""Loans of union equipment to committees: finding them and reading one in full, and the steps of
the workflow that move one along (request, decide, hand over, record returns, cancel).

The steps call the same `apps.loans.services` functions as the REST API, with the same arguments, so
every rule (stock, status, dates, emails, audit) is the service's and none is repeated here. What a
tool adds is what the REST view adds: finding the loan through the caller's committee scope, and
the check that people act only for their own committees unless they hold `loans.manage`.
"""

from typing import Any

from django.shortcuts import get_object_or_404

from apps.catalog.models import Committee, Condition
from apps.core.exceptions import DomainError
from apps.inventory.models import Item
from apps.loans import services
from apps.loans.api import (
    REQUEST_CODES,
    LoanCreateSerializer,
    LoanFilter,
    LoanSerializer,
    LoanViewSet,
    ReturnEntrySerializer,
    loan_queryset,
)
from apps.loans.models import Loan, LoanStatus
from apps.mcp import results
from apps.mcp.registry import ToolContext, tool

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
    lines_property,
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

LIFECYCLE = (
    "A loan starts as 'requested', is then 'approved' (the items are promised to the borrower but "
    "still in the store room) or 'rejected', and an approved one is handed over ('on_loan'), "
    "possibly coming back in batches ('partly_returned') until it is 'returned'. A requested or "
    "approved loan can be 'cancelled'. 'Overdue' means on loan or partly returned and past its due "
    "date."
)
ACTIONS = (
    "`actions` says which steps this key can take on the loan right now (approve, reject, issue, "
    "record_return, cancel, edit); a read-only key is told none."
)
# These two tools make a new record every time they are called and cannot tell a retry from a new
# request (a return is only stopped by the quantity still out). If a call succeeded but its reply
# was lost, trying again would make a second request or count the items as returned twice, so the
# model is told to look first.
RETRY_REQUEST = (
    "If you get no reply (a timeout, say), look with list_loans before calling this again: each "
    "call creates a new request, so repeating it would send a second one."
)
RETRY_RETURN = (
    "If you get no reply, look at the loan with get_loan before calling this again: each call "
    "adds another batch, so repeating it would count the items as returned twice."
)

# A row in a list is a summary. Everything an assistant needs to choose which loan to open, and no
# more: contact details, the decision's wording and the return records come with get_loan.
LIST_FIELDS = (
    "id",
    "reference",
    "status",
    "committee",
    "committee_name",
    "requested_by_name",
    "contact_name",
    "purpose",
    "needed_from",
    "due_date",
    "date_out",
    "is_overdue",
    "days_overdue",
    "returned_at",
    "actions",
)
LIST_LINE_FIELDS = ("id", "item", "item_name", "qty", "returned_qty", "outstanding")
MAX_LINES_IN_LIST = 6

# The single loan. `requested_by` (a user id nobody can use) and `updated_at` are the only things
# the REST payload has that an assistant does not.
DETAIL_FIELDS = (
    "id",
    "reference",
    "status",
    "committee",
    "committee_name",
    "requested_by_name",
    "contact_name",
    "contact_email",
    "contact_phone",
    "purpose",
    "needed_from",
    "due_date",
    "date_out",
    "is_overdue",
    "days_overdue",
    "decided_by_name",
    "decided_at",
    "decision_note",
    "issued_by_name",
    "returned_at",
    "remarks",
    "lines",
    "returns",
    "actions",
    "created_at",
)
RETURN_FIELDS = (
    "id",
    "line",
    "item_name",
    "qty",
    "date",
    "condition",
    "condition_name",
    "remarks",
    "recorded_by_name",
)


@tool(
    name="list_loans",
    title="List loans",
    description=(
        "Lists loans and loan requests, newest first, a page at a time: who is borrowing what, for "
        "when, and what state it is in. You see your own committees' loans, or every committee's "
        f"if your role allows. {LIFECYCLE} Filter by status, committee, overdue, or words in the "
        "contact's name, the purpose, the committee or an item. Each row lists up to "
        f"{MAX_LINES_IN_LIST} of its items (line_count is the total); long purposes are shortened. "
        f"Use get_loan for one loan in full. {ACTIONS}"
    ),
    input_schema=object_schema(
        {
            "status": {
                "type": "array",
                "items": {"type": "string", "enum": [value for value, _ in LoanStatus.choices]},
                "minItems": 1,
                "maxItems": len(LoanStatus.choices),
                "uniqueItems": True,
                "description": "Only loans in any of these states.",
            },
            "committee_id": id_property(
                "Only this borrowing committee's loans (an id from list_committees)."
            ),
            "overdue_only": flag_property(
                "Only loans that are out and past their due date (the ones to chase)."
            ),
            "open_only": flag_property(
                "Only loans that are not finished: requested, approved, on loan or partly returned."
            ),
            "q": text_property(
                "Words to look for in the contact's name, the purpose, the committee's name or an "
                "item's name."
            ),
            **results.paging_properties(),
        }
    ),
    permissions=("loans.view", "loans.view_all"),
)
def list_loans(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loans = filtered(
        LoanFilter,
        loan_queryset(ctx.actor),
        {
            "status": arguments.get("status"),
            "committee": as_int(arguments.get("committee_id")),
            "overdue": True if arguments.get("overdue_only") else None,
            "open": True if arguments.get("open_only") else None,
        },
    )
    loans = searched(loans, LoanViewSet, arguments.get("q"))
    context = serializer_context(ctx)

    def row(loan) -> dict[str, Any]:
        data = LoanSerializer(loan, context=context).data
        summary = clipped(pick(data, LIST_FIELDS), "purpose")
        summary["line_count"] = len(data["lines"])
        summary["lines"] = [
            pick(line, LIST_LINE_FIELDS) for line in data["lines"][:MAX_LINES_IN_LIST]
        ]
        return summary

    return results.paginate(loans, arguments, row)


@tool(
    name="get_loan",
    title="Get one loan",
    description=(
        "Returns one loan in full: the borrower and their contact details, the purpose and dates, "
        "every item line (with the line ids that returns refer to), each batch returned so far "
        "and in what condition, who decided it and why, and what you can do with it next. Find it "
        f"by its number (`id`) or its reference such as LN-00001. {LIFECYCLE} {ACTIONS}"
    ),
    input_schema=object_schema(lookup_properties("loan", "LN-00001")),
    permissions=("loans.view", "loans.view_all"),
)
def get_loan(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loan = find_record(loan_queryset(ctx.actor), arguments, noun="loan", prefix="LN")
    return loan_detail(ctx, loan)


def loan_detail(ctx: ToolContext, loan: Loan) -> dict[str, Any]:
    """The loan in full, as `get_loan` returns it (and so as every step below hands it back).
    `loan` is read afresh through the caller's scope, so what a service has just changed is shown
    and `actions` says what can be done next."""
    loan = get_object_or_404(loan_queryset(ctx.actor), pk=loan.pk)
    data = LoanSerializer(loan, context=serializer_context(ctx)).data
    detail = pick(data, DETAIL_FIELDS)
    detail["returns"] = [pick(record, RETURN_FIELDS) for record in data["returns"]]
    return detail


# --- The steps of the workflow -----------------------------------------------------------------
# Every step below needs a key with the "Read and act" scope (`write=True`) and the permission its
# REST action needs; the dispatcher enforces both before the handler runs, and wraps the call in
# its own savepoint, so a step the service refuses leaves nothing behind. Each hands back the loan
# as `get_loan` shows it. The calls are never idempotent: repeating one is refused by the status
# check (or, for a request, makes a second loan).
MANAGE = ("loans.manage",)
LOAN_NUMBER = (
    "Find the loan by its number (`id`) or its reference such as LN-00001; list_loans and get_loan "
    "show both."
)


def find_loan(ctx: ToolContext, arguments: dict[str, Any]) -> Loan:
    """The loan the arguments name, found through the caller's committee scope: someone else's
    committee's loan is "not found", exactly as the REST API's 404."""
    return find_record(loan_queryset(ctx.actor), arguments, noun="loan", prefix="LN")


def item_lines(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`[{item_id, qty}]` as the `[{item, qty}]` the service takes. Item ids are looked up as the
    REST API looks them up (any item, retired ones included: the service refuses those, by name)."""
    ids = [int(entry["item_id"]) for entry in entries]
    items = Item.objects.in_bulk(ids)
    for item_id in ids:
        if item_id not in items:
            raise DomainError(
                f"There is no item with the id {item_id}. Use search_inventory to find item ids.",
                code="not_found",
            )
    return [
        {"item": items[item_id], "qty": int(entry["qty"])}
        for item_id, entry in zip(ids, entries, strict=True)
    ]


@tool(
    name="request_loan",
    title="Request a loan",
    description=(
        "Asks the Operations Support Committee (OSC) to lend equipment to a committee: which "
        "items and how many, when they are collected and when they come back. You may ask for "
        "your own committees; staff who hold loans.manage may ask for any committee. Nothing is "
        "promised until OSC approves it, so the stock numbers do not change yet. The OSC team is "
        "told about the request and the contact is emailed an acknowledgement at the address you "
        "give, which may be outside the union, so use only an address the person gave you. Check "
        "the items and what is available with search_inventory first; the collection date cannot "
        f"be in the past. Returns the new loan in the same shape as get_loan. {RETRY_REQUEST} "
        f"{CONFIRM}"
    ),
    input_schema=object_schema(
        {
            "committee_id": id_property(
                "The committee that is borrowing (an id from list_committees)."
            ),
            "contact_name": text_property(
                "Who collects the items and answers for the loan.",
                field_limit(LoanCreateSerializer, "contact_name"),
            ),
            "contact_email": email_property(
                "The contact's email address, so they are emailed about the loan; it may be "
                "outside the union, so use only an address the person gave you. Optional."
            ),
            "contact_phone": free_text_property(
                "The contact's phone number. Optional.",
                field_limit(LoanCreateSerializer, "contact_phone"),
            ),
            "purpose": free_text_property("What the items are for, such as an event. Optional."),
            "needed_from": date_property("The day the items are collected."),
            "due_date": date_property("The day the items are due back (not before needed_from)."),
            "remarks": free_text_property("Anything else OSC should know. Optional."),
            "lines": lines_property(
                "The items wanted, each at most once.",
                {
                    "item_id": id_property("The item's number (from search_inventory)."),
                    "qty": qty_property("How many to borrow."),
                },
                required=["item_id", "qty"],
            ),
        },
        required=["committee_id", "contact_name", "needed_from", "due_date", "lines"],
    ),
    permissions=REQUEST_CODES,
    write=True,
)
def request_loan(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    committee = active_record(Committee, arguments["committee_id"], "committee", "list_committees")
    require_own_or_manager(ctx, committee.pk, manage="loans.manage")
    lines = item_lines(arguments["lines"])
    loan = services.create_loan(
        user=ctx.user,
        committee=committee,
        contact_name=text_arg(arguments, "contact_name", required=True),
        contact_email=email_arg(arguments),
        contact_phone=text_arg(arguments, "contact_phone"),
        purpose=text_arg(arguments, "purpose"),
        needed_from=date_arg(arguments, "needed_from"),
        due_date=date_arg(arguments, "due_date"),
        remarks=text_arg(arguments, "remarks"),
        lines=lines,
        manager=ctx.can("loans.manage"),
    )
    return loan_detail(ctx, loan)


@tool(
    name="cancel_loan",
    title="Cancel a loan",
    description=(
        "Cancels a loan that has not been handed over yet (requested or approved), which frees "
        "any stock it had reserved. You may cancel your own committees' loans; staff who hold "
        "loans.manage may cancel any. A loan already handed over cannot be cancelled: record its "
        "return instead. If staff cancel it the borrower is emailed, and if the borrower cancels "
        f"the OSC team is told. {LOAN_NUMBER} Returns the loan in the same shape as get_loan. "
        f"{EMAILED} {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("loan", "LN-00001"),
            "reason": note_property(
                "Why it is cancelled. Optional; the borrower sees it when staff cancel."
            ),
        }
    ),
    permissions=REQUEST_CODES,
    write=True,
    destructive=True,
)
def cancel_loan(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loan = find_loan(ctx, arguments)
    require_own_or_manager(ctx, loan.committee_id, manage="loans.manage")
    loan = services.cancel(
        loan,
        ctx.user,
        note=text_arg(arguments, "reason"),
        by_requester=not ctx.can("loans.manage"),
    )
    return loan_detail(ctx, loan)


@tool(
    name="approve_loan",
    title="Approve a loan request",
    description=(
        "Approves a requested loan: the items are reserved for the borrower, so they stop counting "
        "as available to others, but stay in the store room until handed over with issue_loan. It "
        "fails if there is not enough stock. You may approve fewer (or other) quantities than "
        "were asked by listing those lines. The borrower is emailed. Needs loans.manage. "
        f"{LOAN_NUMBER} Returns the loan in the same shape as get_loan. {EMAILED} {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("loan", "LN-00001"),
            "note": note_property("A message for the borrower, such as what to bring. Optional."),
            "lines": lines_property(
                "Optional: approve a different quantity for some lines than was asked for. Lines "
                "not listed keep their quantity.",
                {
                    "line_id": id_property("The line's number, from the loan's `lines`."),
                    "qty": qty_property("How many to approve for that line."),
                },
                required=["line_id", "qty"],
            ),
        }
    ),
    permissions=MANAGE,
    write=True,
    destructive=True,  # it reserves stock, which changes what everyone else can borrow
)
def approve_loan(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loan = find_loan(ctx, arguments)
    overrides: dict[int, int] = {}
    for row in arguments.get("lines", []):
        line_id = int(row["line_id"])
        if line_id in overrides:
            raise DomainError(
                f"Line {line_id} is listed twice. Give each line once.", code="duplicate_line"
            )
        overrides[line_id] = int(row["qty"])
    loan = services.approve(
        loan, ctx.user, note=text_arg(arguments, "note"), qty_overrides=overrides
    )
    return loan_detail(ctx, loan)


@tool(
    name="reject_loan",
    title="Reject a loan request",
    description=(
        "Rejects a requested loan, and says why so the borrower knows what to change. Only a loan "
        "that is still 'requested' can be rejected. The borrower is emailed the reason. Needs "
        f"loans.manage. {LOAN_NUMBER} Returns the loan in the same shape as get_loan. {EMAILED} "
        f"{CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("loan", "LN-00001"),
            "reason": note_property(
                "Why it is rejected. Required: the borrower is emailed it.", required=True
            ),
        },
        required=["reason"],
    ),
    permissions=MANAGE,
    write=True,
    destructive=True,
)
def reject_loan(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loan = find_loan(ctx, arguments)
    loan = services.reject(loan, ctx.user, note=text_arg(arguments, "reason"))
    return loan_detail(ctx, loan)


@tool(
    name="issue_loan",
    title="Hand over a loan",
    description=(
        "Records that the items have been handed to the borrower: the loan goes on loan and the "
        "items stop counting as in the store room. It works on a requested or an approved loan "
        "(handing over a requested one approves it too) and fails if there is not enough stock. "
        "The borrower is emailed, and the OSC team is warned if an item is running low. Needs "
        f"loans.manage. {LOAN_NUMBER} Returns the loan in the same shape as get_loan. {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("loan", "LN-00001"),
            "date_out": date_property("The day they were handed over. Defaults to today."),
        }
    ),
    permissions=MANAGE,
    write=True,
    destructive=True,  # items leave the store room
)
def issue_loan(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loan = find_loan(ctx, arguments)
    loan = services.issue(loan, ctx.user, date_out=date_arg(arguments, "date_out"))
    return loan_detail(ctx, loan)


@tool(
    name="record_loan_return",
    title="Record items coming back from a loan",
    description=(
        "Records one or more batches of a loan's items coming back, each with the condition they "
        "are in (list_conditions shows the ids). A batch can be smaller than what is out; the loan "
        "is 'partly_returned' until everything is back, then 'returned'. A condition that means "
        "damaged adds to the item's damaged count, and one that means lost reduces what the union "
        "owns, so check the condition with the person. Only a loan that is out can have returns "
        "recorded. The borrower is emailed what came back, and OSC is told about damage or loss. "
        f"Needs loans.manage. {LOAN_NUMBER} Returns the loan in the same shape as "
        f"get_loan. {RETRY_RETURN} {CONFIRM}"
    ),
    input_schema=object_schema(
        {
            **lookup_properties("loan", "LN-00001"),
            "returns": lines_property(
                "What came back, one entry per item line and condition.",
                {
                    "line_id": id_property("The loan line's number, from the loan's `lines`."),
                    "qty": qty_property("How many of that line came back, in this condition."),
                    "condition_id": id_property(
                        "The condition they came back in (an id from list_conditions)."
                    ),
                    "date": date_property("The day they came back. Defaults to today."),
                    "remarks": free_text_property(
                        "A note about this batch. Optional.",
                        field_limit(ReturnEntrySerializer, "remarks"),
                    ),
                },
                required=["line_id", "qty", "condition_id"],
            ),
        },
        required=["returns"],
    ),
    permissions=MANAGE,
    write=True,
    destructive=True,  # a damaged or lost return changes what the union owns
)
def record_loan_return(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    loan = find_loan(ctx, arguments)
    lines = {line.pk: line for line in loan.lines.all()}
    conditions = Condition.objects.in_bulk(
        [int(row["condition_id"]) for row in arguments["returns"]]
    )
    entries = []
    for row in arguments["returns"]:
        line = lines.get(int(row["line_id"]))
        if line is None:
            raise DomainError(
                f"Line {row['line_id']} does not belong to this loan. Use the line ids shown by "
                "get_loan.",
                code="bad_line",
            )
        condition = conditions.get(int(row["condition_id"]))
        if condition is None:
            raise DomainError(
                f"There is no condition with the id {row['condition_id']}. Use list_conditions to "
                "see the ids.",
                code="not_found",
            )
        entries.append(
            {
                "line": line,
                "qty": int(row["qty"]),
                "condition": condition,
                "date": date_arg(row, "date"),
                "remarks": text_arg(row, "remarks"),
            }
        )
    loan = services.record_return(loan, ctx.user, returns=entries)
    return loan_detail(ctx, loan)
