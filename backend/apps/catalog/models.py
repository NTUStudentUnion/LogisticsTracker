"""Editable reference lists (the spreadsheet's `Lists` tab).

Rows are deactivated rather than deleted once they are in use, so history stays intact.
"""

from django.db import models
from django.db.models.functions import Lower

from apps.core.models import TimeStampedModel


class Division(models.TextChoices):
    """The five divisions the union groups its committees under (ntususg.org/excos).

    A fixed list, in the order the union itself shows them. A committee with no division (the union
    as a whole, say) leaves it blank. Keep `frontend/src/lib/divisions.ts` equal to this.
    """

    POLICY = "policy", "Policy"
    FINANCE = "finance", "Finance"
    STUDENT_ACTIVITIES = "student_activities", "Student Activities"
    COMMUNICATIONS = "communications", "Communications"
    SECRETARIAT = "secretariat", "Secretariat"


class Committee(TimeStampedModel):
    """A union committee. Borrowers, storers and item owners are all committees."""

    name = models.CharField(max_length=80, help_text="Short name as used on the floor, e.g. WIC.")
    # Both new columns have a database default (not only a Python one), so the previous release,
    # which does not know them, can still insert a committee while a deploy is in flight.
    full_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        db_default="",
        help_text="The committee's full name, shown in drop-downs. Blank means the short name.",
    )
    division = models.CharField(
        max_length=20,
        choices=Division.choices,
        blank=True,
        default="",
        db_default="",
        help_text="The division the committee belongs to. Blank for the union as a whole.",
    )
    is_operations = models.BooleanField(
        default=False,
        help_text="The committee that runs the store room (OSC). Informational.",
    )
    is_default_owner = models.BooleanField(
        default=False,
        help_text="Pre-selected as the owner when adding union-owned equipment.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(Lower("name"), name="committee_name_ci_unique"),
        ]

    def __str__(self) -> str:
        return self.name


class Location(TimeStampedModel):
    """A physical place where items are kept."""

    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(Lower("name"), name="location_name_ci_unique"),
        ]

    def __str__(self) -> str:
        return self.name


class Condition(TimeStampedModel):
    """The state items come back in. `stock_effect` drives the inventory counts automatically."""

    class StockEffect(models.TextChoices):
        NONE = "none", "No change to stock"
        DAMAGED = "damaged", "Add to the damaged count"
        LOST = "lost", "Remove from owned quantity"

    name = models.CharField(max_length=60)
    stock_effect = models.CharField(
        max_length=10, choices=StockEffect.choices, default=StockEffect.NONE
    )
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(Lower("name"), name="condition_name_ci_unique"),
        ]

    def __str__(self) -> str:
        return self.name
