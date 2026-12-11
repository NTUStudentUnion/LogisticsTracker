"""Loans of union equipment to committees (the spreadsheet's Loan Log).

A *loan* belongs to one borrowing committee and holds one or more *lines* (an item and a
quantity). Items come back through *return records*, as many batches as needed, each with its own
condition (the sheet had three fixed return slots).

Lifecycle:

    requested -> approved -> on_loan -> partly_returned -> returned
         |           |
         +-> rejected, cancelled (from requested or approved)

`on_loan` and `partly_returned` are the "out" states: those quantities are away from the room.
`approved` quantities are *reserved*: still in the room, but promised.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import TimeStampedModel


class LoanStatus(models.TextChoices):
    REQUESTED = "requested", "Requested"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"
    ON_LOAN = "on_loan", "On loan"
    PARTLY_RETURNED = "partly_returned", "Partly returned"
    RETURNED = "returned", "Returned"


OUT_STATUSES = (LoanStatus.ON_LOAN, LoanStatus.PARTLY_RETURNED)
OPEN_STATUSES = (LoanStatus.REQUESTED, LoanStatus.APPROVED, *OUT_STATUSES)
PRE_ISSUE_STATUSES = (LoanStatus.REQUESTED, LoanStatus.APPROVED)


class Loan(TimeStampedModel):
    committee = models.ForeignKey(
        "catalog.Committee", on_delete=models.PROTECT, related_name="loans"
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    contact_name = models.CharField(max_length=120)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    purpose = models.TextField(blank=True, help_text="What the items are for (event, activity).")

    needed_from = models.DateField(help_text="When the borrower wants to collect the items.")
    due_date = models.DateField(help_text="When the items are due back.")
    date_out = models.DateField(null=True, blank=True, help_text="When the items were handed over.")

    status = models.CharField(
        max_length=20, choices=LoanStatus.choices, default=LoanStatus.REQUESTED, db_index=True
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(due_date__gte=F("needed_from")), name="loan_due_on_or_after_needed"
            )
        ]
        indexes = [models.Index(fields=["status", "due_date"])]

    def __str__(self) -> str:
        return f"{self.reference} {self.committee}"

    @property
    def reference(self) -> str:
        return f"LN-{self.pk:05d}" if self.pk else "LN-new"

    @property
    def is_out(self) -> bool:
        return self.status in OUT_STATUSES

    @property
    def is_overdue(self) -> bool:
        return self.is_out and self.due_date < timezone.localdate()

    @property
    def days_overdue(self) -> int:
        return (timezone.localdate() - self.due_date).days if self.is_overdue else 0


class LoanLine(models.Model):
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="loan_lines")
    qty = models.PositiveIntegerField()
    returned_qty = models.PositiveIntegerField(
        default=0, help_text="Kept in step with the return records by loans.services."
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["loan", "item"], name="loanline_loan_item_unique"),
            models.CheckConstraint(condition=Q(qty__gte=1), name="loanline_qty_positive"),
            models.CheckConstraint(
                condition=Q(returned_qty__lte=F("qty")), name="loanline_returned_lte_qty"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.qty} x {self.item}"

    @property
    def outstanding(self) -> int:
        return self.qty - self.returned_qty


class LoanReturn(models.Model):
    """One batch of items coming back, with the condition they came back in."""

    line = models.ForeignKey(LoanLine, on_delete=models.CASCADE, related_name="returns")
    qty = models.PositiveIntegerField()
    date = models.DateField(default=timezone.localdate)
    condition = models.ForeignKey(
        "catalog.Condition", on_delete=models.PROTECT, related_name="returns"
    )
    remarks = models.CharField(max_length=240, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(qty__gte=1), name="loanreturn_qty_positive")
        ]

    def __str__(self) -> str:
        return f"{self.qty} x {self.line.item} returned {self.date}"
