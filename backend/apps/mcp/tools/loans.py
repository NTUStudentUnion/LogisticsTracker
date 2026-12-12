"""Loans of union equipment to committees: finding them, and reading one in full."""

from typing import Any

from apps.loans.api import LoanFilter, LoanSerializer, LoanViewSet, loan_queryset
from apps.loans.models import LoanStatus
from apps.mcp import results
from apps.mcp.registry import ToolContext, tool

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
    data = LoanSerializer(loan, context=serializer_context(ctx)).data
    detail = pick(data, DETAIL_FIELDS)
    detail["returns"] = [pick(record, RETURN_FIELDS) for record in data["returns"]]
    return detail
