from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.core.models import TimeStampedModel


class Item(TimeStampedModel):
    """A kind of equipment kept in one place (the spreadsheet's "Inventory" left-hand side).

    The same equipment in two rooms is two rows, as in the sheet. Only `owned_qty` and
    `damaged_qty` are typed in; how many are on loan or usable in the room are derived from the
    loans (see `apps.loans.stock.with_stock`), so they can never drift out of step.
    """

    name = models.CharField(max_length=120)
    owner = models.ForeignKey(
        "catalog.Committee", on_delete=models.PROTECT, related_name="owned_items"
    )
    location = models.ForeignKey("catalog.Location", on_delete=models.PROTECT, related_name="items")
    owned_qty = models.PositiveIntegerField(default=0)
    damaged_qty = models.PositiveIntegerField(default=0)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(
        default=True, help_text="Retired items are hidden from new loans but keep their history."
    )

    class Meta:
        ordering = ["name", "location__name"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "location", name="item_name_location_unique"),
            models.CheckConstraint(
                condition=Q(damaged_qty__lte=F("owned_qty")), name="item_damaged_lte_owned"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.location})"
