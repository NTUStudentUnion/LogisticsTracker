"""What is stored right now, derived from the ledger of completed entries.

Items are identified by (committee, location, name ignoring case), exactly like the spreadsheet's
right-hand inventory. Services keep the spelling of a name consistent (see `canonical_name`), so
the grouped display name is stable.
"""

from django.db.models import IntegerField, Max, Q, QuerySet, Sum
from django.db.models.functions import Coalesce, Lower

from .models import StorageDirection, StorageEntry, StorageStatus


def stored_items(entries: QuerySet | None = None) -> QuerySet:
    """One row per stored item (dicts): committee, location, item_name, stored_qty and so on.
    Items whose quantity has dropped to zero are left out."""
    entries = StorageEntry.objects.all() if entries is None else entries
    put_in = Coalesce(
        Sum("qty", filter=Q(direction=StorageDirection.PUT_IN), output_field=IntegerField()), 0
    )
    took_out = Coalesce(
        Sum("qty", filter=Q(direction=StorageDirection.TOOK_OUT), output_field=IntegerField()), 0
    )
    return (
        entries.filter(status=StorageStatus.COMPLETED)
        .annotate(name_key=Lower("name"))
        .values("committee", "committee__name", "location", "location__name", "name_key")
        .annotate(
            item_name=Max("name"),
            put_in_qty=put_in,
            took_out_qty=took_out,
            last_put_in=Max("date", filter=Q(direction=StorageDirection.PUT_IN)),
        )
        .annotate(stored_qty=put_in - took_out)
        .filter(stored_qty__gt=0)
        .order_by("committee__name", "location__name", "name_key")
    )


def stored_qty(committee_id: int, location_id: int, name: str) -> int:
    """How many of this item the committee has stored at this location."""
    totals = StorageEntry.objects.filter(
        status=StorageStatus.COMPLETED,
        committee_id=committee_id,
        location_id=location_id,
        name__iexact=name,
    ).aggregate(
        put=Coalesce(Sum("qty", filter=Q(direction=StorageDirection.PUT_IN)), 0),
        took=Coalesce(Sum("qty", filter=Q(direction=StorageDirection.TOOK_OUT)), 0),
    )
    return totals["put"] - totals["took"]


def canonical_name(committee_id: int, location_id: int, name: str) -> str:
    """Tidy whitespace and reuse the spelling already in the ledger, so 'folding chair' and
    'Folding Chair' stay one item."""
    tidy = " ".join(name.split())
    existing = (
        StorageEntry.objects.filter(committee_id=committee_id, location_id=location_id)
        .filter(name__iexact=tidy)
        .order_by("created_at", "id")
        .values_list("name", flat=True)
        .first()
    )
    return existing or tidy
