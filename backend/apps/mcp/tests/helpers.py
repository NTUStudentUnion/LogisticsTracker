"""Helpers the tests of the tools that change things share: what a call left behind.

`Untouched()` is the proof that a refused step changed nothing; `mail` and `audited` read what a
step queued and audited; `effects(act)` reports both for one action so that the same step done
through REST and through a tool can be compared.
"""

import re

from django.db.models import Max

from apps.audit.models import AuditEntry
from apps.inventory.models import Item
from apps.loans.models import Loan, LoanReturn
from apps.notifications.models import EmailMessage
from apps.storage.models import StorageEntry


class _Via:
    """Equal to the audit label of any key the `issue_key` fixture makes, whoever owns it:
    `MCP: Test assistant (AbCd1234)`, where the last part is that key's own random display prefix
    (the member's key and the staff member's key differ in it, and a test that does not care which
    acted compares with `VIA`). Tests that must name the key compare with `via_of(token)`."""

    _PATTERN = re.compile(r"MCP: Test assistant \([A-Za-z0-9_-]{8}\)")
    __hash__ = None  # type: ignore[assignment]  # an equality helper, never a dictionary key

    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and self._PATTERN.fullmatch(other) is not None

    def __repr__(self) -> str:
        return "MCP: Test assistant (<the key's eight-character prefix>)"


VIA = _Via()


def via_of(token) -> str:
    """The exact label one key's audit entries carry."""
    return f"MCP: {token.name} ({token.prefix})"


def mail(event: str | None = None) -> list[tuple[str, str]]:
    """What is queued: (event, recipient), sorted; of one event if given."""
    rows = EmailMessage.objects.all()
    if event:
        rows = rows.filter(event=event)
    return sorted(rows.values_list("event", "to_email"))


def audited(action: str) -> list[AuditEntry]:
    """The audit entries of one action, oldest first."""
    return list(AuditEntry.objects.filter(action=action).order_by("id"))


class Untouched:
    """A snapshot of everything a loan or storage step can change: loans, their lines and returns,
    storage entries, the items, what is queued and what is audited (apart from the key's own
    `token.*` entries, which making a key writes). Take it before a call and assert
    `snapshot == Untouched()` after a refused one."""

    def __init__(self) -> None:
        self.state = (
            list(Loan.objects.order_by("pk").values()),
            list(
                Loan.objects.order_by("pk", "lines__pk").values_list(
                    "lines__pk", "lines__qty", "lines__returned_qty"
                )
            ),
            LoanReturn.objects.count(),
            list(StorageEntry.objects.order_by("pk").values()),
            list(Item.objects.order_by("pk").values("pk", "owned_qty", "damaged_qty")),
            EmailMessage.objects.count(),
            AuditEntry.objects.exclude(action__startswith="token.").count(),
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Untouched) and self.state == other.state


def effects(act) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Run `act()` and report what it queued (event, recipient, category) and audited (actions)."""
    mail_mark = EmailMessage.objects.aggregate(m=Max("id"))["m"] or 0
    audit_mark = AuditEntry.objects.aggregate(m=Max("id"))["m"] or 0
    act()
    queued = sorted(
        EmailMessage.objects.filter(id__gt=mail_mark).values_list("event", "to_email", "category")
    )
    audit_actions = sorted(
        AuditEntry.objects.filter(id__gt=audit_mark)
        .exclude(action__startswith="token.")  # a key made on the way is not part of the step
        .values_list("action", flat=True)
    )
    return queued, audit_actions
