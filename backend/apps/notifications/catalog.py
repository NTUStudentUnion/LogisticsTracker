"""The notification categories users can switch on and off in their settings.

A category groups related emails. Users opt in/out per category (not per individual email), which
keeps the settings screen short. Account emails such as invitations are *transactional*: they are
sent with `category=None` and cannot be switched off.

To add a category: add it here, send with `service.send(category="...")`, and mention it in
backend/apps/notifications/AGENTS.md. No migration is needed (preferences are keyed by the category
string).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    description: str
    default_enabled: bool = True
    # Only users holding this permission are offered (and sent) the category.
    required_permission: str | None = None


CATEGORIES: tuple[Category, ...] = (
    Category(
        "loan_updates",
        "Loan updates",
        "Your loan requests: received, approved or rejected, items handed over, returns recorded.",
    ),
    Category(
        "loan_reminders",
        "Loan reminders",
        "A reminder before borrowed items are due back, and while they are overdue.",
    ),
    Category(
        "storage_updates",
        "Storage updates",
        "Your storage requests: decisions, and confirmation of items put in or taken out.",
    ),
    Category(
        "storage_reminders",
        "Storage reminders",
        "A reminder before the expected removal date of items your committee has in storage.",
    ),
    Category(
        "ops_requests",
        "New requests (OSC)",
        "A committee has submitted a loan or storage request that is waiting for a decision.",
        required_permission="notifications.ops",
    ),
    Category(
        "ops_alerts",
        "Stock alerts (OSC)",
        "Low stock after items go out, and items returned damaged or lost.",
        required_permission="notifications.ops",
    ),
    Category(
        "ops_digest",
        "Weekly digest (OSC)",
        "A weekly summary of what is out, what is overdue and what is waiting for a decision.",
        required_permission="notifications.ops",
    ),
)

CATEGORY_BY_KEY: dict[str, Category] = {c.key: c for c in CATEGORIES}


def category_for(key: str) -> Category:
    return CATEGORY_BY_KEY[key]  # KeyError on a typo is the point: fail loudly
