"""Loan business rules. Views call these; they do all validation, locking, audit and emails.

Every function runs in one transaction. Rows are locked in a fixed order (the loan, then its items
by id) so two people acting at once cannot both promise the last stool or deadlock each other.
Failures raise `DomainError`/`Conflict`, which the API turns into a 400/409 and rolls back.
"""

from collections.abc import Iterable
from datetime import date

from django.db import transaction
from django.utils import timezone

from apps import audit
from apps.catalog.models import Condition
from apps.core.exceptions import Conflict, DomainError
from apps.core.models import SiteSettings
from apps.inventory.models import Item

from . import emails
from .models import (
    OUT_STATUSES,
    PRE_ISSUE_STATUSES,
    Loan,
    LoanLine,
    LoanReturn,
    LoanStatus,
)
from .stock import with_stock

EDITABLE_WHEN_OUT = {
    "due_date",
    "contact_name",
    "contact_email",
    "contact_phone",
    "purpose",
    "remarks",
}
EDITABLE_BEFORE_ISSUE = EDITABLE_WHEN_OUT | {"needed_from"}


def _today() -> date:
    return timezone.localdate()


# --- Locking and stock ---------------------------------------------------------------------------
def _lock_loan(loan_id: int) -> Loan:
    return (
        Loan.objects.select_for_update(of=("self",))
        .select_related("committee", "requested_by", "decided_by", "issued_by")
        .get(pk=loan_id)
    )


def _lock_items(item_ids: Iterable[int]) -> dict[int, Item]:
    """Lock the item rows, then read their stock. (FOR UPDATE cannot be combined with the
    aggregate in `with_stock`, so the two are separate queries inside the same transaction.)"""
    ids = sorted(set(item_ids))
    list(Item.objects.select_for_update(of=("self",)).filter(pk__in=ids).order_by("pk"))
    return {i.pk: i for i in with_stock(Item.objects.filter(pk__in=ids).select_related("location"))}


def _ensure_stock(loan: Loan, stock: dict[int, Item], *, already_reserved: bool) -> None:
    """Every line must fit in what is available. When the loan's own quantities are already
    counted as reserved (it is approved), they are handed back before comparing."""
    problems = []
    for line in loan.lines.select_related("item"):
        s = stock[line.item_id]
        free = s.available + (line.qty if already_reserved else 0)
        if line.qty > free:
            problems.append(f"{line.item.name}: {max(free, 0)} available, {line.qty} requested")
    if problems:
        raise Conflict("Not enough stock. " + "; ".join(problems) + ".", code="insufficient_stock")


def _alert_low_stock(item_ids: Iterable[int]) -> None:
    threshold = SiteSettings.load().low_stock_threshold
    for item in with_stock(Item.objects.filter(pk__in=set(item_ids)).select_related("location")):
        if item.in_room <= threshold:
            emails.stock_alert(item, item.in_room)


def _snapshot(loan: Loan, fields: Iterable[str]) -> dict:
    return {f: str(getattr(loan, f)) if getattr(loan, f) is not None else None for f in fields}


# --- Create --------------------------------------------------------------------------------------
def _validate_dates(needed_from: date, due_date: date) -> None:
    if due_date < needed_from:
        raise DomainError("The due date cannot be before the collection date.", code="bad_dates")


def _normalise_lines(lines: list[dict]) -> list[tuple[Item, int]]:
    if not lines:
        raise DomainError("Add at least one item.", code="no_lines")
    seen: set[int] = set()
    cleaned: list[tuple[Item, int]] = []
    for entry in lines:
        item, qty = entry["item"], int(entry["qty"])
        if item.pk in seen:
            raise DomainError(
                f"{item.name} is listed twice. Combine the quantities.", code="duplicate_item"
            )
        seen.add(item.pk)
        if qty < 1:
            raise DomainError("Quantities must be at least 1.", code="bad_qty")
        if not item.is_active:
            raise DomainError(f"{item.name} is no longer available to borrow.", code="item_retired")
        usable = item.owned_qty - item.damaged_qty
        if qty > usable:
            raise DomainError(f"We only have {usable} usable {item.name} in total.", code="bad_qty")
        cleaned.append((item, qty))
    return cleaned


@transaction.atomic
def create_loan(
    *,
    user,
    committee,
    contact_name: str,
    needed_from: date,
    due_date: date,
    lines: list[dict],
    contact_email: str = "",
    contact_phone: str = "",
    purpose: str = "",
    remarks: str = "",
    manager: bool = False,
    issue_now: bool = False,
    date_out: date | None = None,
) -> Loan:
    """Create a loan request, or (managers) record a loan handed over on the spot."""
    _validate_dates(needed_from, due_date)
    if needed_from < _today() and not manager:
        raise DomainError("The collection date cannot be in the past.", code="bad_dates")
    cleaned = _normalise_lines(lines)

    loan = Loan.objects.create(
        committee=committee,
        requested_by=user,
        contact_name=contact_name.strip(),
        contact_email=contact_email.strip(),
        contact_phone=contact_phone.strip(),
        purpose=purpose,
        remarks=remarks,
        needed_from=needed_from,
        due_date=due_date,
    )
    LoanLine.objects.bulk_create(LoanLine(loan=loan, item=i, qty=q) for i, q in cleaned)
    audit.record(
        user,
        "loan.requested",
        loan,
        f"Requested loan {loan.reference} for {committee.name}",
        {"items": {i.name: q for i, q in cleaned}, "due_date": str(due_date)},
    )
    if issue_now:  # recorded on the spot: the hand-over email replaces the request emails
        return issue(loan, user, date_out=date_out)
    emails.request_submitted(loan)
    return loan


# --- Decisions -----------------------------------------------------------------------------------
@transaction.atomic
def approve(
    loan: Loan, user, *, note: str = "", qty_overrides: dict[int, int] | None = None
) -> Loan:
    loan = _lock_loan(loan.pk)
    if loan.status != LoanStatus.REQUESTED:
        raise Conflict("Only requested loans can be approved.", code="wrong_status")
    if qty_overrides:
        by_id = {line.pk: line for line in loan.lines.select_related("item")}
        for line_id, qty in qty_overrides.items():
            line = by_id.get(line_id)
            if line is None:
                raise DomainError("That line does not belong to this loan.", code="bad_line")
            usable = line.item.owned_qty - line.item.damaged_qty
            if not 1 <= qty <= usable:
                raise DomainError(
                    f"Choose between 1 and {usable} for {line.item.name}.", code="bad_qty"
                )
            line.qty = qty
            line.save(update_fields=["qty"])
    stock = _lock_items(loan.lines.values_list("item_id", flat=True))
    _ensure_stock(loan, stock, already_reserved=False)

    loan.status = LoanStatus.APPROVED
    loan.decided_by, loan.decided_at, loan.decision_note = user, timezone.now(), note.strip()
    loan.save()
    audit.record(user, "loan.approved", loan, f"Approved loan {loan.reference}")
    emails.request_approved(loan)
    return loan


@transaction.atomic
def reject(loan: Loan, user, *, note: str) -> Loan:
    loan = _lock_loan(loan.pk)
    if loan.status != LoanStatus.REQUESTED:
        raise Conflict("Only requested loans can be rejected.", code="wrong_status")
    if not note.strip():
        raise DomainError(
            "Please give a reason, so the borrower knows what to change.", code="reason_required"
        )
    loan.status = LoanStatus.REJECTED
    loan.decided_by, loan.decided_at, loan.decision_note = user, timezone.now(), note.strip()
    loan.save()
    audit.record(
        user, "loan.rejected", loan, f"Rejected loan {loan.reference}", {"reason": note.strip()}
    )
    emails.request_rejected(loan)
    return loan


@transaction.atomic
def cancel(loan: Loan, user, *, note: str = "", by_requester: bool) -> Loan:
    loan = _lock_loan(loan.pk)
    if loan.status not in PRE_ISSUE_STATUSES:
        raise Conflict(
            "Only loans that have not been handed over can be cancelled.", code="wrong_status"
        )
    loan.status = LoanStatus.CANCELLED
    if not by_requester:
        loan.decided_by, loan.decided_at = user, timezone.now()
        loan.decision_note = note.strip()
    loan.save()
    audit.record(user, "loan.cancelled", loan, f"Cancelled loan {loan.reference}")
    emails.request_cancelled(loan, by_requester=by_requester)
    return loan


# --- Hand-over and returns -----------------------------------------------------------------------
@transaction.atomic
def issue(loan: Loan, user, *, date_out: date | None = None) -> Loan:
    """Hand the items over. Allowed straight from `requested` (the decision is implied)."""
    loan = _lock_loan(loan.pk)
    if loan.status not in PRE_ISSUE_STATUSES:
        raise Conflict("This loan has already been handed over or closed.", code="wrong_status")
    date_out = date_out or _today()
    if date_out > _today():
        raise DomainError("The hand-over date cannot be in the future.", code="bad_dates")

    item_ids = list(loan.lines.values_list("item_id", flat=True))
    stock = _lock_items(item_ids)
    _ensure_stock(loan, stock, already_reserved=loan.status == LoanStatus.APPROVED)

    loan.status = LoanStatus.ON_LOAN
    loan.date_out = date_out
    loan.issued_by = user
    if loan.decided_by_id is None:
        loan.decided_by, loan.decided_at = user, timezone.now()
    loan.save()
    audit.record(
        user, "loan.issued", loan, f"Handed over loan {loan.reference}", {"date_out": str(date_out)}
    )
    emails.loan_issued(loan)
    _alert_low_stock(item_ids)
    return loan


@transaction.atomic
def record_return(loan: Loan, user, *, returns: list[dict]) -> Loan:
    """Record one or more batches coming back. Each entry: line (LoanLine), qty, condition,
    optional date and remarks. The condition may change the item's damaged/owned counts."""
    loan = _lock_loan(loan.pk)
    if loan.status not in OUT_STATUSES:
        raise Conflict("Only items that are out on loan can be returned.", code="wrong_status")
    if not returns:
        raise DomainError("Enter at least one returned quantity.", code="no_returns")

    lines = {line.pk: line for line in loan.lines.select_related("item")}
    stock = _lock_items(line.item_id for line in lines.values())
    items = {pk: Item.objects.get(pk=pk) for pk in stock}  # fresh, locked rows to modify
    batch: list[LoanReturn] = []

    for entry in returns:
        line = lines.get(entry["line"].pk)
        if line is None:
            raise DomainError("That line does not belong to this loan.", code="bad_line")
        qty = int(entry["qty"])
        returned_on = entry.get("date") or _today()
        condition: Condition = entry["condition"]
        if qty < 1:
            raise DomainError("Returned quantities must be at least 1.", code="bad_qty")
        # `line.returned_qty` is bumped after each entry, so repeated entries for one line are
        # checked against what is still out after the earlier ones.
        if qty > line.outstanding:
            raise DomainError(
                f"Only {line.outstanding} {line.item.name} are still out.", code="too_many_returned"
            )
        if returned_on > _today():
            raise DomainError("The return date cannot be in the future.", code="bad_dates")
        if not condition.is_active:
            raise DomainError(
                f"The condition '{condition.name}' is no longer in use.", code="bad_condition"
            )

        record = LoanReturn.objects.create(
            line=line,
            qty=qty,
            date=returned_on,
            condition=condition,
            remarks=entry.get("remarks", ""),
            recorded_by=user,
        )
        line.returned_qty += qty
        line.save(update_fields=["returned_qty"])
        _apply_condition(items[line.item_id], condition, qty, user, loan)
        batch.append(record)

    loan.refresh_from_db()
    complete = all(line.outstanding == 0 for line in loan.lines.all())
    loan.status = LoanStatus.RETURNED if complete else LoanStatus.PARTLY_RETURNED
    loan.returned_at = timezone.now() if complete else None
    loan.save()

    audit.record(
        user,
        "loan.returned",
        loan,
        f"Recorded {'final ' if complete else ''}return for loan {loan.reference}",
        {"returned": [f"{r.line.item.name} x {r.qty} ({r.condition.name})" for r in batch]},
    )
    emails.returns_recorded(loan, batch, complete=complete)
    problems = [r for r in batch if r.condition.stock_effect != Condition.StockEffect.NONE]
    if problems:
        emails.return_problem(loan, problems)
    return loan


def _apply_condition(item: Item, condition: Condition, qty: int, user, loan: Loan) -> None:
    """Damaged returns raise the item's damaged count; lost ones reduce what we own."""
    effect = condition.stock_effect
    if effect == Condition.StockEffect.NONE:
        return
    before = {"owned_qty": item.owned_qty, "damaged_qty": item.damaged_qty}
    if effect == Condition.StockEffect.DAMAGED:
        item.damaged_qty += qty
    else:
        if item.owned_qty - qty < item.damaged_qty:
            raise DomainError(
                f"Cannot write off {qty} {item.name}: the damaged count would exceed what is "
                "owned. Correct the inventory first.",
                code="inventory_inconsistent",
            )
        item.owned_qty -= qty
    item.save(update_fields=["owned_qty", "damaged_qty", "updated_at"])
    after = {"owned_qty": item.owned_qty, "damaged_qty": item.damaged_qty}
    audit.record(
        user,
        "item.updated",
        item,
        f"{item.name}: {condition.name.lower()} on return of loan {loan.reference}",
        {k: [before[k], after[k]] for k in after if before[k] != after[k]},
    )


# --- Editing -------------------------------------------------------------------------------------
@transaction.atomic
def update_loan(
    loan: Loan, user, *, changes: dict, lines: list[dict] | None, manager: bool
) -> Loan:
    """Edit details (and, before hand-over, the items). Requesters may edit their own request
    while it is still waiting; managers may also edit approved loans and extend a loan that is
    out."""
    loan = _lock_loan(loan.pk)
    if loan.status in PRE_ISSUE_STATUSES:
        if loan.status == LoanStatus.APPROVED and not manager:
            raise Conflict(
                "An approved loan can only be changed by the Operations Support Committee.",
                code="wrong_status",
            )
        allowed = EDITABLE_BEFORE_ISSUE
    elif loan.status in OUT_STATUSES and manager:
        allowed = EDITABLE_WHEN_OUT
        if lines is not None:
            raise Conflict("Items cannot be changed after hand-over.", code="wrong_status")
    else:
        raise Conflict("This loan can no longer be edited.", code="wrong_status")

    forbidden = set(changes) - allowed
    if forbidden:
        raise DomainError(f"Cannot change: {', '.join(sorted(forbidden))}.", code="not_editable")

    before = _snapshot(loan, changes)
    for field, value in changes.items():
        setattr(loan, field, value)
    _validate_dates(loan.needed_from, loan.due_date)
    if "needed_from" in changes and loan.needed_from < _today() and not manager:
        raise DomainError("The collection date cannot be in the past.", code="bad_dates")
    loan.save()

    if lines is not None:
        cleaned = _normalise_lines(lines)
        loan.lines.all().delete()
        LoanLine.objects.bulk_create(LoanLine(loan=loan, item=i, qty=q) for i, q in cleaned)
        stock = _lock_items(i.pk for i, _ in cleaned)
        _ensure_stock(loan, stock, already_reserved=loan.status == LoanStatus.APPROVED)

    after = _snapshot(loan, changes)
    diff = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
    if lines is not None:
        diff["items"] = {i.name: q for i, q in cleaned}
    if diff:
        audit.record(user, "loan.updated", loan, f"Updated loan {loan.reference}", diff)
    return loan
