"""Default reference data, taken from the spreadsheet's `Lists` tab. Idempotent."""

from .models import Committee, Condition, Location

# (name, is_operations, is_default_owner)
COMMITTEES = [
    ("CC", False, False),
    ("CLO", False, False),
    ("EC", False, False),
    ("FSO", False, False),
    ("HRC", False, False),
    ("ITC", False, False),
    ("MODE", False, False),
    ("NTUFEST", False, False),
    ("OHC", False, False),
    ("OSC", True, False),
    ("RPC", False, False),
    ("SIC", False, False),
    ("STUDENTS UNION", False, True),
    ("UOC", False, False),
    ("U-SHOP", False, False),
    ("USO", False, False),
    ("WIC", False, False),
    ("WW", False, False),
]

LOCATIONS = [
    "Meeting Room (SAC)",
    "SU Store Room",
    "SU Room",
    "Global Lounge",
    "Athena",
    "Minerva",
]

# (name, stock effect)
CONDITIONS = [
    ("Good", Condition.StockEffect.NONE),
    ("Minor damage", Condition.StockEffect.NONE),
    ("Damaged", Condition.StockEffect.DAMAGED),
    ("Missing parts", Condition.StockEffect.DAMAGED),
    ("Lost", Condition.StockEffect.LOST),
]


def seed_catalog() -> None:
    for name, is_operations, is_default_owner in COMMITTEES:
        Committee.objects.get_or_create(
            name__iexact=name,
            defaults={
                "name": name,
                "is_operations": is_operations,
                "is_default_owner": is_default_owner,
            },
        )
    for name in LOCATIONS:
        Location.objects.get_or_create(name__iexact=name, defaults={"name": name})
    for order, (name, effect) in enumerate(CONDITIONS, start=1):
        Condition.objects.get_or_create(
            name__iexact=name, defaults={"name": name, "stock_effect": effect, "sort_order": order}
        )
