"""The emails a loan can cause. Each function builds the content and queues it through the
notification service; none of them sends anything directly (see apps.notifications.service)."""

from datetime import date

from django.utils import timezone

from apps.notifications.content import EmailContent, link
from apps.notifications.service import ops_recipients, recipients_for, send

from .models import Loan, LoanReturn


def fmt_date(value: date) -> str:
    """NTUSU house style: `3 Nov 2020`."""
    return f"{value.day} {value:%b} {value.year}"


def items_text(loan: Loan) -> str:
    return "\n".join(f"{line.item.name} x {line.qty}" for line in loan.lines.all())


def _people(loan: Loan):
    """The borrowers: the contact person, plus the requester when they belong to the borrowing
    committee. (Operations staff who record a loan for a committee are not the borrower, so they
    do not get the borrower's reminders.) Deduplicated; account holders' preferences apply."""
    requester = loan.requested_by
    if requester is not None and loan.committee_id not in requester.committee_ids:
        requester = None
    return recipients_for(requester, loan.contact_email)


def _url(loan: Loan) -> str:
    return link(f"/loans/{loan.pk}")


def _details(loan: Loan) -> list[tuple[str, str]]:
    return [
        ("Reference", loan.reference),
        ("Committee", loan.committee.name),
        ("Items", items_text(loan)),
        ("Collect from", fmt_date(loan.needed_from)),
        ("Due back", fmt_date(loan.due_date)),
    ]


def _related(loan: Loan) -> tuple[str, int]:
    return ("loan", loan.pk)


def request_submitted(loan: Loan) -> None:
    who = loan.contact_name or "A committee member"
    details = _details(loan) + ([("Purpose", loan.purpose)] if loan.purpose else [])
    send(
        "ops_requests",
        ops_recipients(),
        EmailContent(
            subject=f"New loan request {loan.reference} from {loan.committee.name}",
            heading="A loan request is waiting for a decision",
            paragraphs=[f"{who} from {loan.committee.name} has requested equipment."],
            details=details,
            action_label="Review the request",
            action_url=_url(loan),
        ),
        event="loan.requested",
        related=_related(loan),
    )
    send(
        "loan_updates",
        _people(loan),
        EmailContent(
            subject=f"We have received your loan request {loan.reference}",
            heading="Request received",
            paragraphs=[
                "Thank you. The Operations Committee will review your request and email you "
                "as soon as it has been decided."
            ],
            details=_details(loan),
            action_label="View your request",
            action_url=_url(loan),
        ),
        event="loan.request_received",
        related=_related(loan),
    )


def request_approved(loan: Loan) -> None:
    notes = (
        [f"Note from the Operations Committee:\n{loan.decision_note}"] if loan.decision_note else []
    )
    send(
        "loan_updates",
        _people(loan),
        EmailContent(
            subject=f"Your loan request {loan.reference} was approved",
            heading="Your loan request was approved",
            paragraphs=[
                "The items are reserved for you. Please collect them from the store room on "
                f"{fmt_date(loan.needed_from)}."
            ],
            details=_details(loan),
            notes=notes,
            action_label="View your loan",
            action_url=_url(loan),
        ),
        event="loan.approved",
        related=_related(loan),
    )


def request_rejected(loan: Loan) -> None:
    send(
        "loan_updates",
        _people(loan),
        EmailContent(
            subject=f"Your loan request {loan.reference} was not approved",
            heading="Your loan request was not approved",
            paragraphs=["Sorry, the Operations Committee could not approve this request."],
            details=_details(loan),
            notes=[f"Reason:\n{loan.decision_note}"] if loan.decision_note else [],
            action_label="View your request",
            action_url=_url(loan),
        ),
        event="loan.rejected",
        related=_related(loan),
    )


def request_cancelled(loan: Loan, *, by_requester: bool) -> None:
    if by_requester:
        send(
            "ops_requests",
            ops_recipients(),
            EmailContent(
                subject=f"Loan request {loan.reference} was cancelled",
                heading="A loan request was cancelled",
                paragraphs=[
                    f"{loan.committee.name} cancelled their request. Any reservation is released."
                ],
                details=_details(loan),
                action_label="View the request",
                action_url=_url(loan),
            ),
            event="loan.cancelled_by_requester",
            related=_related(loan),
        )
        return
    send(
        "loan_updates",
        _people(loan),
        EmailContent(
            subject=f"Your loan {loan.reference} was cancelled",
            heading="Your loan was cancelled",
            paragraphs=["The Operations Committee cancelled this loan."],
            details=_details(loan),
            notes=[f"Note:\n{loan.decision_note}"] if loan.decision_note else [],
            action_label="View the loan",
            action_url=_url(loan),
        ),
        event="loan.cancelled",
        related=_related(loan),
    )


def loan_issued(loan: Loan) -> None:
    send(
        "loan_updates",
        _people(loan),
        EmailContent(
            subject=f"Items handed over for loan {loan.reference}",
            heading="Your items have been handed over",
            paragraphs=[f"Please return them by {fmt_date(loan.due_date)}."],
            details=_details(loan),
            action_label="View your loan",
            action_url=_url(loan),
        ),
        event="loan.issued",
        related=_related(loan),
    )


def returns_recorded(loan: Loan, batch: list[LoanReturn], *, complete: bool) -> None:
    lines = "\n".join(f"{r.line.item.name} x {r.qty} ({r.condition.name.lower()})" for r in batch)
    outstanding = sum(line.outstanding for line in loan.lines.all())
    paragraphs = (
        ["Everything has been returned. Thank you."]
        if complete
        else [
            f"{outstanding} item(s) are still out. Please return them by {fmt_date(loan.due_date)}."
        ]
    )
    send(
        "loan_updates",
        _people(loan),
        EmailContent(
            subject=f"Return recorded for loan {loan.reference}",
            heading="Loan complete" if complete else "Part of your loan was returned",
            paragraphs=paragraphs,
            details=[("Reference", loan.reference), ("Returned just now", lines)],
            action_label="View your loan",
            action_url=_url(loan),
        ),
        event="loan.returned" if complete else "loan.partly_returned",
        related=_related(loan),
    )


def return_problem(loan: Loan, problems: list[LoanReturn]) -> None:
    lines = "\n".join(
        f"{r.line.item.name} x {r.qty}: {r.condition.name}"
        + (f" ({r.remarks})" if r.remarks else "")
        for r in problems
    )
    send(
        "ops_alerts",
        ops_recipients(),
        EmailContent(
            subject=f"Damaged or lost items on loan {loan.reference}",
            heading="Items came back damaged or lost",
            paragraphs=[f"{loan.committee.name} returned items that need attention."],
            details=[
                ("Loan", loan.reference),
                ("Committee", loan.committee.name),
                ("Items", lines),
            ],
            action_label="View the loan",
            action_url=_url(loan),
        ),
        event="loan.return_problem",
        related=_related(loan),
    )


def stock_alert(item, in_room: int) -> None:
    send(
        "ops_alerts",
        ops_recipients(),
        EmailContent(
            subject=f"Low stock: {item.name}",
            heading="Stock is low",
            paragraphs=[f"Only {in_room} usable {item.name} left in {item.location.name}."],
            details=[
                ("Item", item.name),
                ("Location", item.location.name),
                ("Usable in the room", str(in_room)),
            ],
            action_label="Open inventory",
            action_url=link("/inventory"),
        ),
        event="stock.low",
        related=("item", item.pk),
        dedupe_key=f"stock-low:{item.pk}:{timezone.localdate().isoformat()}",
    )


# --- Reminders (sent by jobs.py; the dedupe key makes each one go out once) ----------------------
def due_soon(loan: Loan, days_left: int, *, dedupe_key: str) -> None:
    send(
        "loan_reminders",
        _people(loan),
        EmailContent(
            subject=f"Reminder: loan {loan.reference} is due back in {days_left} day(s)",
            heading="Your loan is due back soon",
            paragraphs=[f"Please return the items by {fmt_date(loan.due_date)}."],
            details=_details(loan),
            action_label="View your loan",
            action_url=_url(loan),
        ),
        event="loan.due_soon",
        related=_related(loan),
        dedupe_key=dedupe_key,
    )


def due_today(loan: Loan, *, dedupe_key: str) -> None:
    send(
        "loan_reminders",
        _people(loan),
        EmailContent(
            subject=f"Reminder: loan {loan.reference} is due back today",
            heading="Your loan is due back today",
            paragraphs=["Please return the items to the store room today."],
            details=_details(loan),
            action_label="View your loan",
            action_url=_url(loan),
        ),
        event="loan.due_today",
        related=_related(loan),
        dedupe_key=dedupe_key,
    )


def overdue(loan: Loan, days_over: int, *, dedupe_key: str) -> None:
    send(
        "loan_reminders",
        _people(loan),
        EmailContent(
            subject=f"Overdue: loan {loan.reference} is {days_over} day(s) late",
            heading="Your loan is overdue",
            paragraphs=[
                f"The items were due back on {fmt_date(loan.due_date)}. Please return them as "
                "soon as you can, or contact the Operations Committee if you need more time."
            ],
            details=_details(loan),
            action_label="View your loan",
            action_url=_url(loan),
        ),
        event="loan.overdue",
        related=_related(loan),
        dedupe_key=dedupe_key,
    )
