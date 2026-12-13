"""Default reference data, taken from the spreadsheet's `Lists` tab. Idempotent."""

from .models import Committee, Condition, Division, Location

# (short name, full name, division, is_operations, is_default_owner)
#
# Full names and divisions are the union's own, from ntususg.org (the "Ussociates" page lists each
# committee under its division, and the "EXCOs" page the divisions). The short names are the
# spreadsheet's. PRC and OLC are on that page but were not in the spreadsheet. STUDENTS UNION is the
# union itself, owner of equipment no committee owns, so it sits in no division.
COMMITTEES = [
    ("CC", "Communications Committee", Division.COMMUNICATIONS, False, False),
    ("CLO", "Corporate Liaison Office", Division.FINANCE, False, False),
    ("EC", "Editorial Committee", Division.COMMUNICATIONS, False, False),
    ("FSO", "Finance Strategy Office", Division.FINANCE, False, False),
    ("HRC", "Human Resource Committee", Division.SECRETARIAT, False, False),
    ("ITC", "Information and Technology Committee", Division.SECRETARIAT, False, False),
    (
        "MODE",
        "Ministerial Open Discussion and Events Committee",
        Division.STUDENT_ACTIVITIES,
        False,
        False,
    ),
    ("NTUFEST", "NTU Fest Committee", Division.STUDENT_ACTIVITIES, False, False),
    ("OHC", "Open House Committee", Division.STUDENT_ACTIVITIES, False, False),
    ("OLC", "Orientation Liaison Committee", Division.STUDENT_ACTIVITIES, False, False),
    ("OSC", "Operations Support Committee", Division.SECRETARIAT, True, False),
    ("PRC", "Public Relations Committee", Division.COMMUNICATIONS, False, False),
    ("RPC", "Research and Policy Committee", Division.POLICY, False, False),
    ("SIC", "Student Integration Committee", Division.STUDENT_ACTIVITIES, False, False),
    ("STUDENTS UNION", "NTU Students' Union", "", False, True),
    ("UOC", "Union Orientation Committee", Division.STUDENT_ACTIVITIES, False, False),
    ("U-SHOP", "U-Shop Committee", Division.FINANCE, False, False),
    ("USO", "Union Strategy Office", Division.SECRETARIAT, False, False),
    ("WIC", "Wellbeing Initiatives Committee", Division.POLICY, False, False),
    ("WW", "Welcome Week Committee", Division.STUDENT_ACTIVITIES, False, False),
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
    # `get_or_create` with `defaults` only fills in a committee that does not exist yet. A committee
    # that does (including its full name and division, which an administrator may have edited, or
    # cleared on purpose) is never touched, so a deploy never undoes an edit.
    for name, full_name, division, is_operations, is_default_owner in COMMITTEES:
        Committee.objects.get_or_create(
            name__iexact=name,
            defaults={
                "name": name,
                "full_name": full_name,
                "division": division,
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
