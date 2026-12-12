"""The emails storage requests can cause. They queue through the notification service."""

from apps.notifications.content import EmailContent, fmt_date, link
from apps.notifications.service import ops_recipients, recipients_for, send

from .models import StorageDirection, StorageEntry


def _people(entry: StorageEntry):
    """The contact person, plus the requester when they belong to the committee (OSC staff who
    record an entry for someone else are not the owner of the items)."""
    requester = entry.requested_by
    if requester is not None and entry.committee_id not in requester.committee_ids:
        requester = None
    return recipients_for(requester, entry.contact_email)


def _url(entry: StorageEntry) -> str:
    return link(f"/storage/requests/{entry.pk}")


def _verb(entry: StorageEntry) -> str:
    return "put in" if entry.direction == StorageDirection.PUT_IN else "taken out"


def _details(entry: StorageEntry) -> list[tuple[str, str]]:
    rows = [
        ("Reference", entry.reference),
        ("Committee", entry.committee.name),
        ("Item", f"{entry.name} x {entry.qty}"),
        ("Location", entry.location.name),
        ("Request", f"Items to be {_verb(entry)}"),
    ]
    if entry.remove_by:
        rows.append(("Expected removal", fmt_date(entry.remove_by)))
    return rows


def _related(entry: StorageEntry) -> tuple[str, int]:
    return ("storage", entry.pk)


def request_submitted(entry: StorageEntry) -> None:
    send(
        "ops_requests",
        ops_recipients(),
        EmailContent(
            subject=f"New storage request {entry.reference} from {entry.committee.name}",
            heading="A storage request is waiting for a decision",
            paragraphs=[f"{entry.contact_name} from {entry.committee.name} sent a request."],
            details=_details(entry) + ([("Remarks", entry.remarks)] if entry.remarks else []),
            action_label="Review the request",
            action_url=_url(entry),
        ),
        event="storage.requested",
        related=_related(entry),
    )
    send(
        "storage_updates",
        _people(entry),
        EmailContent(
            subject=f"We have received your storage request {entry.reference}",
            heading="Request received",
            paragraphs=[
                "The Operations Support Committee will review it and email you its decision."
            ],
            details=_details(entry),
            action_label="View your request",
            action_url=_url(entry),
        ),
        event="storage.request_received",
        related=_related(entry),
    )


def request_approved(entry: StorageEntry) -> None:
    send(
        "storage_updates",
        _people(entry),
        EmailContent(
            subject=f"Your storage request {entry.reference} was approved",
            heading="Your storage request was approved",
            paragraphs=[
                "Please bring the items to the store room."
                if entry.direction == StorageDirection.PUT_IN
                else "You can collect the items from the store room."
            ],
            details=_details(entry),
            notes=[f"Note from the Operations Support Committee:\n{entry.decision_note}"]
            if entry.decision_note
            else [],
            action_label="View your request",
            action_url=_url(entry),
        ),
        event="storage.approved",
        related=_related(entry),
    )


def request_rejected(entry: StorageEntry) -> None:
    send(
        "storage_updates",
        _people(entry),
        EmailContent(
            subject=f"Your storage request {entry.reference} was not approved",
            heading="Your storage request was not approved",
            paragraphs=["Sorry, the Operations Support Committee could not approve this request."],
            details=_details(entry),
            notes=[f"Reason:\n{entry.decision_note}"] if entry.decision_note else [],
            action_label="View your request",
            action_url=_url(entry),
        ),
        event="storage.rejected",
        related=_related(entry),
    )


def request_cancelled(entry: StorageEntry, *, by_requester: bool) -> None:
    if by_requester:
        send(
            "ops_requests",
            ops_recipients(),
            EmailContent(
                subject=f"Storage request {entry.reference} was cancelled",
                heading="A storage request was cancelled",
                paragraphs=[f"{entry.committee.name} cancelled their request."],
                details=_details(entry),
                action_label="View the request",
                action_url=_url(entry),
            ),
            event="storage.cancelled_by_requester",
            related=_related(entry),
        )
        return
    send(
        "storage_updates",
        _people(entry),
        EmailContent(
            subject=f"Your storage request {entry.reference} was cancelled",
            heading="Your storage request was cancelled",
            paragraphs=["The Operations Support Committee cancelled this request."],
            details=_details(entry),
            notes=[f"Note:\n{entry.decision_note}"] if entry.decision_note else [],
            action_label="View the request",
            action_url=_url(entry),
        ),
        event="storage.cancelled",
        related=_related(entry),
    )


def completed(entry: StorageEntry) -> None:
    """The confirmation the committee keeps: what exactly went in or out, and when."""
    send(
        "storage_updates",
        _people(entry),
        EmailContent(
            subject=f"Storage confirmed: {entry.name} x {entry.qty} {_verb(entry)}",
            heading="Storage recorded",
            paragraphs=[
                f"We recorded that these items were {_verb(entry)} on {fmt_date(entry.date)}."
            ],
            details=_details(entry),
            action_label="View the record",
            action_url=_url(entry),
        ),
        event="storage.completed",
        related=_related(entry),
    )


# --- Reminders (sent by jobs.py; the dedupe key makes each one go out once) -----------------------
def removal_due(entry: StorageEntry, still_stored: int, days_left: int, *, dedupe_key: str) -> None:
    if days_left > 0:
        subject = f"Reminder: collect {entry.name} within {days_left} day(s)"
        text = f"Your committee planned to remove these items by {fmt_date(entry.remove_by)}."
    elif days_left == 0:
        subject = f"Reminder: collect {entry.name} today"
        text = "Your committee planned to remove these items today."
    else:
        subject = f"{entry.name} is past its removal date"
        text = (
            f"These items were due to be removed on {fmt_date(entry.remove_by)}. Please collect "
            "them, or tell the Operations Support Committee if you need to keep them longer."
        )
    send(
        "storage_reminders",
        _people(entry),
        EmailContent(
            subject=subject,
            heading="Items waiting in the store room",
            paragraphs=[text],
            details=[
                ("Item", entry.name),
                ("Location", entry.location.name),
                ("Still stored", str(still_stored)),
                ("Expected removal", fmt_date(entry.remove_by)),
            ],
            action_label="Request a take-out",
            action_url=link("/storage"),
        ),
        event="storage.removal_reminder",
        related=_related(entry),
        dedupe_key=dedupe_key,
    )
