"""Items other committees keep in the store room (the spreadsheet's Storage Log).

The ledger is the single source of truth: what a committee currently has stored is *derived* by
adding up its completed `put_in` entries and subtracting its completed `took_out` entries (see
`apps.storage.stock`). Nothing about stored quantities is ever typed in directly.

Lifecycle of an entry:

    requested -> approved -> completed          (completed entries are the ones that count)
         |           |
         +-> rejected, cancelled (from requested or approved)

OSC can also record an entry that already happened (a walk-in), which goes straight to completed.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import TimeStampedModel


class StorageDirection(models.TextChoices):
    PUT_IN = "put_in", "Put in"
    TOOK_OUT = "took_out", "Took out"


class StorageStatus(models.TextChoices):
    REQUESTED = "requested", "Requested"
    APPROVED = "approved", "Approved"
    COMPLETED = "completed", "Completed"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


OPEN_STATUSES = (StorageStatus.REQUESTED, StorageStatus.APPROVED)


class StorageEntry(TimeStampedModel):
    committee = models.ForeignKey(
        "catalog.Committee", on_delete=models.PROTECT, related_name="storage_entries"
    )
    name = models.CharField(max_length=120, help_text="What is being stored.")
    location = models.ForeignKey(
        "catalog.Location", on_delete=models.PROTECT, related_name="storage_entries"
    )
    direction = models.CharField(max_length=10, choices=StorageDirection.choices)
    qty = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=StorageStatus.choices, default=StorageStatus.REQUESTED, db_index=True
    )

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    contact_name = models.CharField(max_length=120)
    contact_email = models.EmailField(blank=True)
    remove_by = models.DateField(
        null=True, blank=True, help_text="When the committee expects to collect it (put-ins only)."
    )
    remarks = models.TextField(blank=True)

    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    date = models.DateField(
        null=True, blank=True, help_text="The day the items actually went in or out."
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "storage entries"
        constraints = [
            models.CheckConstraint(condition=Q(qty__gte=1), name="storageentry_qty_positive"),
            models.CheckConstraint(
                condition=Q(remove_by__isnull=True) | Q(direction="put_in"),
                name="storageentry_remove_by_only_put_in",
            ),
        ]
        indexes = [
            models.Index(fields=["committee", "location", "status"]),
            models.Index(fields=["status", "remove_by"]),
        ]

    def __str__(self) -> str:
        return f"{self.reference} {self.get_direction_display()} {self.qty} x {self.name}"

    @property
    def reference(self) -> str:
        return f"ST-{self.pk:05d}" if self.pk else "ST-new"

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    @property
    def days_past_removal(self) -> int:
        """Days after `remove_by` for a completed put-in; 0 if not applicable or not yet due."""
        if self.direction != StorageDirection.PUT_IN or not self.remove_by:
            return 0
        return max((timezone.localdate() - self.remove_by).days, 0)
