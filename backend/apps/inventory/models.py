import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.core.models import TimeStampedModel

from . import media
from .images import CAPTION_MAX_LENGTH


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


class ItemImage(TimeStampedModel):
    """One photo of an item. The first by `position` is the cover shown in lists.

    The bytes live in the media storage (see `apps.inventory.media`) as two WebP derivatives whose
    keys are derived from `token`, so a row can never point at a key chosen by a client. Rows are
    created, reordered and deleted only through `apps.inventory.services`, which holds the item
    row locked so the limit and the positions (0, 1, 2, ... without gaps) stay correct.
    """

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="images")
    token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    caption = models.CharField(max_length=CAPTION_MAX_LENGTH, blank=True)
    position = models.PositiveSmallIntegerField()
    width = models.PositiveIntegerField(help_text="Of the full-size image, in pixels.")
    height = models.PositiveIntegerField(help_text="Of the full-size image, in pixels.")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            # Deferred so a reorder can move rows around within its transaction.
            models.UniqueConstraint(
                fields=["item", "position"],
                name="itemimage_item_position_unique",
                deferrable=models.Deferrable.DEFERRED,
            ),
        ]

    def __str__(self) -> str:
        return f"Photo {self.position + 1} of {self.item}"

    @property
    def full_key(self) -> str:
        return media.image_key(self.item_id, self.token, "full")

    @property
    def thumb_key(self) -> str:
        return media.image_key(self.item_id, self.token, "thumb")
