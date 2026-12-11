"""Numbers and short lists describing the state of the store room.

The functions take querysets, so the same code serves the signed-in user's dashboard (scoped to
their committees) and the weekly operations digest (everything).
"""

from datetime import date, timedelta

from django.db.models import QuerySet

from apps.inventory.models import Item
from apps.loans.models import OUT_STATUSES, Loan, LoanStatus
from apps.loans.stock import with_stock
from apps.storage.models import StorageDirection, StorageEntry, StorageStatus
from apps.storage.stock import stored_items

LIST_SIZE = 5
LOW_STOCK_LIST_SIZE = 10


def _loan_brief(loan: Loan) -> dict:
    return {
        "id": loan.pk,
        "reference": loan.reference,
        "committee_name": loan.committee.name,
        "status": loan.status,
        "due_date": loan.due_date,
        "days_overdue": loan.days_overdue,
    }


def _entry_brief(entry: StorageEntry) -> dict:
    return {
        "id": entry.pk,
        "reference": entry.reference,
        "committee_name": entry.committee.name,
        "direction": entry.direction,
        "name": entry.name,
        "qty": entry.qty,
    }


def loan_summary(loans: QuerySet, today: date, due_soon_days: int) -> dict:
    out = loans.filter(status__in=OUT_STATUSES)
    overdue = out.filter(due_date__lt=today)
    due_soon = out.filter(due_date__gte=today, due_date__lte=today + timedelta(days=due_soon_days))
    waiting = loans.filter(status=LoanStatus.REQUESTED)
    return {
        "waiting": waiting.count(),
        "to_hand_over": loans.filter(status=LoanStatus.APPROVED).count(),
        "out": out.count(),
        "overdue": overdue.count(),
        "due_soon": due_soon.count(),
        "overdue_list": [
            _loan_brief(loan)
            for loan in overdue.select_related("committee").order_by("due_date", "id")[:LIST_SIZE]
        ],
        "waiting_list": [
            _loan_brief(loan)
            for loan in waiting.select_related("committee").order_by("created_at", "id")[:LIST_SIZE]
        ],
    }


def storage_summary(entries: QuerySet, today: date) -> dict:
    waiting = entries.filter(status=StorageStatus.REQUESTED)
    rows = list(stored_items(entries))
    stored_keys = {(r["committee"], r["location"], r["name_key"]) for r in rows}
    overdue_puts = entries.filter(
        status=StorageStatus.COMPLETED,
        direction=StorageDirection.PUT_IN,
        remove_by__lt=today,
    ).values("committee", "location", "name")
    past_removal = sum(
        1 for e in overdue_puts if (e["committee"], e["location"], e["name"].lower()) in stored_keys
    )
    return {
        "waiting": waiting.count(),
        "stored_items": len(rows),
        "stored_qty": sum(r["stored_qty"] for r in rows),
        "past_removal": past_removal,
        "waiting_list": [
            _entry_brief(e)
            for e in waiting.select_related("committee").order_by("created_at", "id")[:LIST_SIZE]
        ],
    }


def inventory_summary(low_stock_threshold: int) -> dict:
    low = with_stock(Item.objects.filter(is_active=True).select_related("location")).filter(
        in_room__lte=low_stock_threshold
    )
    return {
        "item_count": Item.objects.filter(is_active=True).count(),
        "low_stock_count": low.count(),
        "low_stock": [
            {
                "id": item.pk,
                "name": item.name,
                "location_name": item.location.name,
                "in_room": item.in_room,
            }
            for item in low.order_by("in_room", "name")[:LOW_STOCK_LIST_SIZE]
        ],
    }
