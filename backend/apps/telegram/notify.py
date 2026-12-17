"""Mirroring email notifications to Telegram.

`apps.notifications.service.send` calls `mirror(...)` with the same content it is turning into
email, so every event with a category reaches linked people on Telegram too, to the same
recipients, under the same category and (separately) their own Telegram choice. There is no second
list of events.

**A Telegram copy is a summary, not the email.** A bot chat is stored on Telegram's servers and is
not end-to-end encrypted, so only what the message needs is sent: the title, the opening lines,
the rows on a whitelist (reference, committee, items, dates, counts: never the free text a person
typed into a request, such as its purpose or remarks), and any note cut to a few lines, with a
button to the site for the rest. A row whose label is not on the list is left out, so a new event
cannot start carrying something new to Telegram without someone deciding it should
(`SAFE_LABELS`).
"""

import html
import logging
from collections.abc import Iterable

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import prefetch_related_objects

from apps.accounts.models import User
from apps.notifications.catalog import Category, category_for
from apps.notifications.content import EmailContent
from apps.notifications.service import Recipient, categories_for

from . import outbox
from .models import TelegramAccount, TelegramPreference

logger = logging.getLogger(__name__)

SAFE_LABELS = frozenset(
    {
        "Reference",
        "Loan",
        "Committee",
        "Items",
        "Item",
        "Location",
        "Request",
        "Collect from",
        "Due back",
        "Expected removal",
        "Still stored",
        "Returned just now",
        "Usable in the room",
        "Loan requests waiting",
        "Storage requests waiting",
        "Approved, to hand over",
        "Loans currently out",
        "Overdue loans",
        "Stored past removal date",
        "Items low on stock",
    }
)
# "Due back in the next 2 days" in the digest: the number varies, so it is matched by its start.
SAFE_PREFIXES = ("Due back",)

VALUE_LIMIT = 300
NOTE_LIMIT = 250
PARAGRAPHS = 2

# The events whose opening paragraphs say only what the system knows (references, committee and item
# names, dates, counts), so they may go to Telegram. **A closed list on purpose**: an event not on
# it sends no paragraph at all. `loan.requested` and `storage.requested` are left off because
# their first paragraph names the contact person as the requester typed them ("Alice Tan (call
# 9123 4567) from OSC has requested equipment"), and `test_notify_privacy.py` drives every real
# event with sentinel contact details and free text to show none of it reaches Telegram.
PARAGRAPH_EVENTS = frozenset(
    {
        "loan.request_received",
        "loan.approved",
        "loan.rejected",
        "loan.cancelled",
        "loan.cancelled_by_requester",
        "loan.issued",
        "loan.partly_returned",
        "loan.returned",
        "loan.return_problem",
        "loan.due_soon",
        "loan.due_today",
        "loan.overdue",
        "stock.low",
        "storage.request_received",
        "storage.approved",
        "storage.rejected",
        "storage.cancelled",
        "storage.cancelled_by_requester",
        "storage.completed",
        "storage.removal_reminder",
        "ops.digest",
    }
)
# Rows whose label is on the whitelist but whose value, for one event, carries what a person typed:
# `loan.return_problem` puts the remarks recorded with each return inside its `Items` row.
ROWS_DROPPED = {"loan.return_problem": frozenset({"Items"})}


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _safe_label(label: str) -> bool:
    return label in SAFE_LABELS or label.startswith(SAFE_PREFIXES)


def summary(content: EmailContent, event: str = "") -> str:
    """The Telegram HTML for `content`: see the note at the top of this module."""
    parts = [f"<b>{html.escape(content.subject)}</b>"]
    if event in PARAGRAPH_EVENTS:
        parts += [html.escape(_clip(p, VALUE_LIMIT)) for p in content.paragraphs[:PARAGRAPHS] if p]
    dropped = ROWS_DROPPED.get(event, frozenset())
    rows = [
        f"<b>{html.escape(label)}:</b> {html.escape(_clip(value, VALUE_LIMIT))}"
        for label, value in content.details
        if _safe_label(label) and label not in dropped and value
    ]
    if rows:
        parts.append("\n".join(rows))
    for note in content.notes:
        head, _, body = note.partition("\n")
        if body:
            parts.append(f"<b>{html.escape(head)}</b>\n{html.escape(_clip(body, NOTE_LIMIT))}")
        else:
            parts.append(html.escape(_clip(note, NOTE_LIMIT)))
    return "\n\n".join(parts)


def buttons(
    content: EmailContent, event: str, related: tuple[str, int] | None, category: str = ""
) -> list[list[dict[str, str]]]:
    """A View button (the site's address must be https, which is all Telegram will open from a
    button), and, on a new request, Approve and Reject for the Operations Support Committee: the
    gateway checks the person's permission and their Telegram access again when one is pressed."""
    rows: list[list[dict[str, str]]] = []
    if related and event in ("loan.requested", "storage.requested"):
        kind = "l" if related[0] == "loan" else "s"
        rows.append(
            [
                {"text": "✅ Approve", "callback_data": f"a:{kind}:{related[1]}:approve"},
                {"text": "✖ Reject", "callback_data": f"a:{kind}:{related[1]}:reject"},
            ]
        )
    if content.action_url and settings.PUBLIC_BASE_URL.startswith("https://"):
        rows.append([{"text": content.action_label or "View", "url": content.action_url}])
    if category:  # the kind this message belongs to can be switched off from it
        label = category_for(category).label
        rows.append([{"text": f"🔕 Turn off {label}"[:60], "callback_data": f"q:off:{category}"}])
    return rows


# --- A person's own choice, per category ---------------------------------------------------------
def preference_map(user: User) -> dict[str, bool]:
    explicit = dict(user.telegram_preferences.values_list("category", "enabled"))
    return {c.key: explicit.get(c.key, True) for c in categories_for(user)}


def enabled_users(users: Iterable[User], category: Category) -> list[User]:
    """The `users`, in the order given, who may have `category` (they hold its permission) and have
    not switched it off for Telegram. At most two queries however many people there are: `mirror`
    runs inside the caller's request, so an alert to thirty staff must not cost thirty."""
    users = list(users)
    if category.required_permission:
        # `has_permission` reads the person's role: fetch every role not already loaded at once.
        prefetch_related_objects(users, "role")
        users = [u for u in users if u.has_permission(category.required_permission)]
    # No row means on, so only the rows that say off matter.
    off = set(
        TelegramPreference.objects.filter(
            user_id__in=[u.pk for u in users], category=category.key, enabled=False
        ).values_list("user_id", flat=True)
    )
    return [u for u in users if u.pk not in off]


def set_preferences(user: User, choices: dict[str, bool]) -> dict[str, bool]:
    allowed = {c.key for c in categories_for(user)}
    unknown = sorted(set(choices) - allowed)
    if unknown:
        raise ValueError(f"Unknown or unavailable categories: {', '.join(unknown)}")
    for key, enabled in choices.items():
        TelegramPreference.objects.update_or_create(
            user=user, category=key, defaults={"enabled": bool(enabled)}
        )
    return preference_map(user)


# --- The hook ------------------------------------------------------------------------------------
def mirror(
    category: str | None,
    recipients: Iterable[Recipient],
    content: EmailContent,
    *,
    event: str,
    dedupe_key: str | None = None,
    related: tuple[str, int] | None = None,
) -> int:
    """Queue the Telegram copy of a notification for each recipient who is a linked person, can be
    messaged and has not turned the category off. Returns how many were queued. Never raises: the
    email must go out whatever Telegram does."""
    if not settings.TELEGRAM_ENABLED or not category:
        return 0
    try:
        # The whole of it runs in a savepoint: a database error anywhere here (reading the
        # accounts or a preference, not only queueing) would otherwise leave the caller's
        # transaction aborted, and the person's change and its email would be rolled back with it.
        with transaction.atomic():
            cat = category_for(category)
            people = {
                r.user.pk: r.user for r in recipients if r.user is not None and r.user.is_active
            }
            if not people:
                return 0
            queued = 0
            accounts = list(TelegramAccount.objects.filter(user__in=people, can_message=True))
            text = summary(content, event)
            keyboard = buttons(content, event, related, category)
            # Decided for everyone together (two queries at most), not person by person.
            wanting = {u.pk for u in enabled_users((people[a.user_id] for a in accounts), cat)}
            for account in accounts:
                if account.user_id not in wanting:
                    continue
                user = people[account.user_id]
                key = f"{dedupe_key}|tg|{user.pk}" if dedupe_key else None
                try:
                    # One savepoint per person: a database error (two passes racing to queue the
                    # same reminder) must neither leave the caller's transaction aborted nor cost
                    # the others their copy.
                    with transaction.atomic():
                        message = outbox.queue(
                            account.telegram_id,
                            text,
                            event=event,
                            user=user,
                            category=category,
                            buttons=keyboard,
                            related=related,
                            dedupe_key=key,
                        )
                except IntegrityError:
                    continue
                queued += message is not None
            return queued
    except Exception:  # a failure here must never take the email, or the change, down with it
        logger.exception("Could not queue the Telegram copy of %s", event)
        return 0
