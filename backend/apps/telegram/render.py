"""What the bot says: Telegram HTML text, buttons, and the actions the gateway hands back.

Everything a person typed that ends up in a message (names, purposes, notes, item names) goes
through `esc`, because Telegram's HTML parse mode treats `<`, `>` and `&` as markup and a message
it cannot parse is refused. Records are shown as a summary: a Telegram chat is stored on
Telegram's servers, so the contact's email and phone are left out of the bot (the site shows
them), and free text is cut.
"""

import html
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.conf import settings

from apps.notifications.content import link

from .util import clip_html

MAX_ACTIONS = 5
LINES_PER_PAGE = 8

Button = dict[str, str]
Keyboard = list[list[Button]]


# --- Text ----------------------------------------------------------------------------------------
def esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def clip(text: Any, limit: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def day(value: str | date | None) -> str:
    """A date as the union writes them: `3 Nov 2020`."""
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value[:10])
        except ValueError:
            return value
    return f"{value.day} {value:%b} {value.year}"


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


LOAN_STATUS = {
    "requested": "Requested",
    "approved": "Approved",
    "rejected": "Rejected",
    "cancelled": "Cancelled",
    "on_loan": "On loan",
    "partly_returned": "Partly returned",
    "returned": "Returned",
}
ENTRY_STATUS = {
    "requested": "Requested",
    "approved": "Approved",
    "completed": "Completed",
    "rejected": "Rejected",
    "cancelled": "Cancelled",
}


BUTTON_LIMIT = 60  # Telegram's longest button text, in characters


def loan_button_label(row: dict[str, Any]) -> str:
    """One loan as a button's text. The reference and the late or status part are kept whole: a
    long committee name is shortened instead, so an overdue loan still says so on its button."""
    head = f"{row['reference']} · "
    tail = (
        f"{plural(row['days_overdue'], 'day')} late"
        if row.get("is_overdue")
        else LOAN_STATUS.get(row["status"], row["status"])
    )
    room = BUTTON_LIMIT - len(head) - len(" · ") - len(tail)
    committee = " ".join(str(row["committee_name"]).split())
    if room < 2:
        return f"{head}{tail}"[:BUTTON_LIMIT]
    if len(committee) > room:
        committee = committee[: room - 1].rstrip() + "…"
    return f"{head}{committee} · {tail}"


def loan_card(loan: dict[str, Any]) -> str:
    status = LOAN_STATUS.get(loan["status"], loan["status"])
    lines = [
        f"<b>{esc(loan['reference'])}</b> · {esc(loan['committee_name'])} · <i>{esc(status)}</i>"
    ]
    if loan.get("contact_name"):
        lines.append(f"Borrower: {esc(loan['contact_name'])}")
    when = [f"Collect from {day(loan['needed_from'])}", f"due back {day(loan['due_date'])}"]
    if loan.get("date_out"):
        when.insert(0, f"handed over {day(loan['date_out'])}")
    lines.append(esc(" · ".join(when)))
    if loan.get("is_overdue"):
        lines.append(f"⚠️ <b>{esc(plural(loan['days_overdue'], 'day'))} overdue</b>")
    items = []
    for line in loan.get("lines", []):
        extra = ""
        if line.get("returned_qty"):
            extra = f" (returned {line['returned_qty']}, {line['outstanding']} still out)"
        items.append(f"• {esc(line['item_name'])} × {line['qty']}{esc(extra)}")
    if items:
        lines.append("\n".join(items))
    if loan.get("purpose"):
        lines.append(f"Purpose: {esc(clip(loan['purpose']))}")
    if loan.get("decision_note"):
        lines.append(f"Note: {esc(clip(loan['decision_note']))}")
    return "\n".join(lines)


def entry_line(row: dict[str, Any]) -> str:
    what = "put in" if row["direction"] == "put_in" else "take out"
    status = ENTRY_STATUS.get(row["status"], row["status"])
    return (
        f"{row['reference']} · {row['committee_name']} · {what} {row['name']} × {row['qty']} · "
        f"{status}"
    )


def entry_card(entry: dict[str, Any]) -> str:
    status = ENTRY_STATUS.get(entry["status"], entry["status"])
    what = "Put in" if entry["direction"] == "put_in" else "Take out"
    lines = [
        f"<b>{esc(entry['reference'])}</b> · {esc(entry['committee_name'])} · <i>{esc(status)}</i>",
        f"{what}: {esc(entry['name'])} × {entry['qty']} at {esc(entry['location_name'])}",
    ]
    if entry.get("contact_name"):
        lines.append(f"Contact: {esc(entry['contact_name'])}")
    if entry.get("remove_by"):
        late = entry.get("days_past_removal")
        flag = f" ⚠️ {plural(late, 'day')} past" if late and late > 0 else ""
        lines.append(f"Remove by {esc(day(entry['remove_by']))}{esc(flag)}")
    if entry.get("remarks"):
        lines.append(f"Remarks: {esc(clip(entry['remarks']))}")
    if entry.get("decision_note"):
        lines.append(f"Note: {esc(clip(entry['decision_note']))}")
    return "\n".join(lines)


def item_line(row: dict[str, Any]) -> str:
    return (
        f"{row['name']} · {row['owner_name']} · {row['location_name']} · "
        f"{row['available']} available of {row['owned_qty']}"
    )


def stored_line(row: dict[str, Any]) -> str:
    where = row.get("location_name", "")
    return f"{row.get('committee_name', '')} · {row['name']} × {row['stored_qty']} · {where}"


# --- Buttons -------------------------------------------------------------------------------------
def btn(text: str, data: str) -> Button:
    if len(data.encode()) > 64:  # Telegram refuses a longer callback: a bug here, not user input
        raise ValueError(f"callback data too long: {data!r}")
    return {"text": text[:60], "callback_data": data}


def menu_button() -> Button:
    """Back to the home screen: on every card and list, so no screen is a dead end."""
    return btn("◀ Menu", "m:home")


def grid(buttons: list[Button], width: int = 2) -> Keyboard:
    """The buttons in rows of `width`."""
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


def url_button(text: str, path: str) -> list[Button]:
    """A link to the site, as a row, or nothing when the site is not https (Telegram only opens
    https addresses from a button)."""
    if not settings.PUBLIC_BASE_URL.startswith("https://"):
        return []
    return [{"text": text, "url": link(path)}]


def loan_buttons(loan: dict[str, Any]) -> Keyboard:
    """What can be done with a loan, from its own `actions` (which already say what *this* person,
    with the access they gave the bot, may do). Pressing one only starts the step: it is checked
    again, and confirmed, before anything happens."""
    actions = loan.get("actions") or {}
    rows: Keyboard = []
    first = [
        btn(label, f"a:l:{loan['id']}:{verb}")
        for verb, label in (
            ("approve", "✅ Approve"),
            ("reject", "✖ Reject"),
            ("issue", "📦 Hand over"),
        )
        if actions.get(verb)
    ]
    second = []
    if actions.get("record_return"):
        second.append(btn("↩ Record return", f"a:l:{loan['id']}:return"))
    if actions.get("cancel"):
        second.append(btn("🚫 Cancel loan", f"a:l:{loan['id']}:cancel"))
    rows += [row for row in (first, second) if row]
    rows.append(url_button("Open on the site", f"/loans/{loan['id']}"))
    rows.append([menu_button()])
    return rows


def entry_buttons(entry: dict[str, Any]) -> Keyboard:
    actions = entry.get("actions") or {}
    rows: Keyboard = []
    first = [
        btn(label, f"a:s:{entry['id']}:{verb}")
        for verb, label in (
            ("approve", "✅ Approve"),
            ("reject", "✖ Reject"),
            ("complete", "📦 Mark as done"),
        )
        if actions.get(verb)
    ]
    if first:
        rows.append(first)
    if actions.get("cancel"):
        rows.append([btn("🚫 Cancel request", f"a:s:{entry['id']}:cancel")])
    rows.append(url_button("Open on the site", f"/storage/requests/{entry['id']}"))
    rows.append([menu_button()])
    return rows


def pager(kind: str, page: int, has_more: bool, extra: str = "") -> list[Button]:
    row = []
    suffix = f":{extra}" if extra else ""
    if page > 1:
        row.append(btn("◀ Back", f"p:{kind}:{page - 1}{suffix}"))
    if has_more:
        row.append(btn("More ▶", f"p:{kind}:{page + 1}{suffix}"))
    return row


# --- The actions the gateway returns -------------------------------------------------------------
@dataclass
class Reply:
    """What to do in answer to one update. The Serverless bot runs these and nothing else."""

    chat_id: int
    callback_id: str | None = None
    message_id: int | None = None
    actions: list[dict[str, Any]] = field(default_factory=list)
    answered: bool = False

    def _add(self, method: str, params: dict[str, Any]) -> None:
        if len(self.actions) < MAX_ACTIONS:
            self.actions.append({"method": method, "params": params})

    def send(self, text: str, keyboard: Keyboard | None = None) -> None:
        params: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": clip_html(text, 4000),
            "parse_mode": "HTML",
        }
        if keyboard:
            params["reply_markup"] = {"inline_keyboard": [row for row in keyboard if row]}
        params["link_preview_options"] = {"is_disabled": True}
        self._add("sendMessage", params)

    def edit(self, text: str, keyboard: Keyboard | None = None) -> None:
        """Replace the message a button was pressed on; a new message when there is none."""
        if self.message_id is None:
            return self.send(text, keyboard)
        params: dict[str, Any] = {
            "chat_id": self.chat_id,
            "message_id": self.message_id,
            "text": clip_html(text, 4000),
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
            "reply_markup": {"inline_keyboard": [row for row in (keyboard or []) if row]},
        }
        self._add("editMessageText", params)

    def answer(self, text: str = "", *, alert: bool = False) -> None:
        if self.callback_id is not None and not self.answered:
            self.answered = True  # Telegram takes the first answer; the rest would only use a slot
            params: dict[str, Any] = {"callback_query_id": self.callback_id}
            if text:
                params |= {"text": text[:190], "show_alert": alert}
            self._add("answerCallbackQuery", params)
