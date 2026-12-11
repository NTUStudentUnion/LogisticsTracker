"""Storage business rules. Views call these; they validate, lock, audit and queue emails.

Everything runs in one transaction. A committee's row is locked while its stock is checked, so two
take-outs completed at the same moment cannot both claim the last item.
"""

from datetime import date

from django.db import transaction
from django.utils import timezone

from apps import audit
from apps.catalog.models import Committee
from apps.core.exceptions import Conflict, DomainError

from . import emails
from .models import OPEN_STATUSES, StorageDirection, StorageEntry, StorageStatus
from .stock import canonical_name, stored_qty

EDITABLE_OPEN = {"name", "location", "qty", "remove_by", "contact_name", "contact_email", "remarks"}
EDITABLE_COMPLETED = {"remove_by", "contact_name", "contact_email", "remarks"}


def _today() -> date:
    return timezone.localdate()


def _lock(entry_id: int) -> StorageEntry:
    entry = (
        StorageEntry.objects.select_for_update(of=("self",))
        .select_related("committee", "location", "requested_by")
        .get(pk=entry_id)
    )
    # Serialise everything that touches this committee's stock.
    Committee.objects.select_for_update().get(pk=entry.committee_id)
    return entry


def _ensure_stored(entry: StorageEntry) -> None:
    """A take-out cannot be for more than the committee has stored at that location."""
    if entry.direction != StorageDirection.TOOK_OUT:
        return
    have = stored_qty(entry.committee_id, entry.location_id, entry.name)
    if entry.qty > have:
        raise Conflict(
            f"{entry.committee.name} has {have} {entry.name} stored at {entry.location.name}, "
            f"so {entry.qty} cannot be taken out.",
            code="insufficient_stored",
        )


def _validate_fields(entry: StorageEntry) -> None:
    if not entry.name.strip():
        raise DomainError("Say what is being stored.", code="name_required")
    if entry.qty < 1:
        raise DomainError("The quantity must be at least 1.", code="bad_qty")
    if not entry.committee.is_active:
        raise DomainError("That committee is no longer active.", code="committee_inactive")
    if entry.remove_by is not None:
        if entry.direction != StorageDirection.PUT_IN:
            raise DomainError("Only items being put in can have a removal date.", code="bad_dates")
        if entry.remove_by < _today() and entry.status in OPEN_STATUSES:
            raise DomainError("The removal date cannot be in the past.", code="bad_dates")


# --- Create --------------------------------------------------------------------------------------
@transaction.atomic
def create_entry(
    *,
    user,
    committee: Committee,
    name: str,
    location,
    direction: str,
    qty: int,
    contact_name: str,
    contact_email: str = "",
    remove_by: date | None = None,
    remarks: str = "",
    record_now: bool = False,
    date_done: date | None = None,
) -> StorageEntry:
    """Request a storage change, or (OSC) record one that has already happened."""
    Committee.objects.select_for_update().get(pk=committee.pk)
    entry = StorageEntry(
        committee=committee,
        name=canonical_name(committee.pk, location.pk, name),
        location=location,
        direction=direction,
        qty=qty,
        requested_by=user,
        contact_name=contact_name.strip(),
        contact_email=contact_email.strip(),
        remove_by=remove_by,
        remarks=remarks,
    )
    _validate_fields(entry)
    _ensure_stored(entry)
    entry.save()
    audit.record(
        user,
        "storage.requested",
        entry,
        f"Requested {entry.get_direction_display().lower()} {entry.qty} x {entry.name} "
        f"for {committee.name}",
        {"location": location.name, "remove_by": str(remove_by) if remove_by else None},
    )
    if record_now:
        return complete(entry, user, date_done=date_done)
    emails.request_submitted(entry)
    return entry


# --- Decisions -----------------------------------------------------------------------------------
@transaction.atomic
def approve(entry: StorageEntry, user, *, note: str = "") -> StorageEntry:
    entry = _lock(entry.pk)
    if entry.status != StorageStatus.REQUESTED:
        raise Conflict("Only requested items can be approved.", code="wrong_status")
    _ensure_stored(entry)
    entry.status = StorageStatus.APPROVED
    entry.decided_by, entry.decided_at, entry.decision_note = user, timezone.now(), note.strip()
    entry.save()
    audit.record(user, "storage.approved", entry, f"Approved storage request {entry.reference}")
    emails.request_approved(entry)
    return entry


@transaction.atomic
def reject(entry: StorageEntry, user, *, note: str) -> StorageEntry:
    entry = _lock(entry.pk)
    if entry.status != StorageStatus.REQUESTED:
        raise Conflict("Only requested items can be rejected.", code="wrong_status")
    if not note.strip():
        raise DomainError("Please give a reason.", code="reason_required")
    entry.status = StorageStatus.REJECTED
    entry.decided_by, entry.decided_at, entry.decision_note = user, timezone.now(), note.strip()
    entry.save()
    audit.record(
        user,
        "storage.rejected",
        entry,
        f"Rejected storage request {entry.reference}",
        {"reason": note.strip()},
    )
    emails.request_rejected(entry)
    return entry


@transaction.atomic
def cancel(entry: StorageEntry, user, *, note: str = "", by_requester: bool) -> StorageEntry:
    entry = _lock(entry.pk)
    if entry.status not in OPEN_STATUSES:
        raise Conflict("Only requests that are still open can be cancelled.", code="wrong_status")
    entry.status = StorageStatus.CANCELLED
    if not by_requester:
        entry.decided_by, entry.decided_at = user, timezone.now()
        entry.decision_note = note.strip()
    entry.save()
    audit.record(user, "storage.cancelled", entry, f"Cancelled storage request {entry.reference}")
    emails.request_cancelled(entry, by_requester=by_requester)
    return entry


@transaction.atomic
def complete(entry: StorageEntry, user, *, date_done: date | None = None) -> StorageEntry:
    """Record that the items really went in or out. This is the step that changes the stock."""
    entry = _lock(entry.pk)
    if entry.status not in OPEN_STATUSES:
        raise Conflict("This request has already been completed or closed.", code="wrong_status")
    date_done = date_done or _today()
    if date_done > _today():
        raise DomainError("The date cannot be in the future.", code="bad_dates")
    _ensure_stored(entry)

    entry.status = StorageStatus.COMPLETED
    entry.date = date_done
    entry.completed_by, entry.completed_at = user, timezone.now()
    if entry.decided_by_id is None:
        entry.decided_by, entry.decided_at = user, entry.completed_at
    entry.save()
    audit.record(
        user,
        "storage.completed",
        entry,
        f"{entry.get_direction_display()}: {entry.qty} x {entry.name} for {entry.committee.name}",
        {"date": str(date_done)},
    )
    emails.completed(entry)
    return entry


# --- Editing -------------------------------------------------------------------------------------
@transaction.atomic
def update_entry(entry: StorageEntry, user, *, changes: dict, manager: bool) -> StorageEntry:
    """Requesters can edit their own request while it is waiting; OSC can also edit approved ones,
    and tidy up the details (not the quantities) of completed ones."""
    entry = _lock(entry.pk)
    if entry.status == StorageStatus.REQUESTED or (
        entry.status == StorageStatus.APPROVED and manager
    ):
        allowed = EDITABLE_OPEN
    elif entry.status == StorageStatus.COMPLETED and manager:
        allowed = EDITABLE_COMPLETED
    else:
        raise Conflict("This entry can no longer be edited.", code="wrong_status")
    forbidden = set(changes) - allowed
    if forbidden:
        raise DomainError(f"Cannot change: {', '.join(sorted(forbidden))}.", code="not_editable")

    before = {k: str(getattr(entry, k)) for k in changes}
    for field, value in changes.items():
        setattr(entry, field, value)
    if {"name", "location"} & set(changes):
        entry.name = canonical_name(entry.committee_id, entry.location_id, entry.name)
    _validate_fields(entry)
    if entry.status in OPEN_STATUSES:
        _ensure_stored(entry)
    entry.save()

    after = {k: str(getattr(entry, k)) for k in changes}
    diff = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
    if diff:
        audit.record(user, "storage.updated", entry, f"Updated {entry.reference}", diff)
    return entry
