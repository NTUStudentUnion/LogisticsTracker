"""Doing things from Telegram: confirmations, questions the bot asks, and the guided requests.

**Nothing changes without a confirmation tap.** Every step that changes anything ends in
`ask_confirm`: a `Pending` row bound to this Telegram chat, used once, good for ten minutes, that
holds the tool and its arguments. Pressing Confirm claims it atomically (so a double tap, or a
replay of an old button, does nothing) and then runs the tool *as the person*
(`principal.call`), where their current role, committees and chosen access are checked again. A
person on read-only access is stopped before they are asked anything, and again by the tool.

The guided requests (`/request`) are small forms kept in a `Conversation` row (one per chat,
fifteen minutes of patience). A form never writes anything itself: when it has its answers it shows
a summary and asks for the confirmation above.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.utils import timezone

from apps.catalog.models import Committee, Condition, Location
from apps.core.models import SiteSettings
from apps.mcp.registry import REGISTRY

from . import linking, principal, render
from .models import Conversation, Pending, TelegramAccount
from .render import Reply, btn, esc
from .util import is_number

CONFIRM_LIFETIME = timedelta(minutes=10)
CONVERSATION_LIFETIME = timedelta(minutes=15)
MAX_LINES = 10  # items in one request
MAX_TEXT = 300  # the longest free text a form takes (a purpose, remarks, a reason)


def tool_limit(tool: str, argument: str) -> int:
    """The longest text the MCP tool `tool` takes for `argument` (its schema's `maxLength`).

    A form ends when its last answer is given: the conversation is deleted as the Confirm card is
    built, and only then does the tool check the arguments. A question that allows more than the
    tool does would send the person all the way to Confirm and lose the form there, so a question
    asks for no more than this."""
    return REGISTRY[tool].input_schema["properties"][argument]["maxLength"]


NEED_ACT = "To do this from Telegram, switch on Read and act on your Profile page first."


# --- Confirming ----------------------------------------------------------------------------------
def ask_confirm(
    account: TelegramAccount,
    reply: Reply,
    *,
    kind: str,
    payload: dict[str, Any],
    text: str,
    yes: str = "✅ Yes, do it",
    no: str = "✖ No, go back",
    extra: list[list[dict[str, str]]] | None = None,
) -> None:
    """Show `text` with two buttons, `yes` and `no` (the words say what each does, so the person
    never has to guess what Cancel means here), and `extra` rows above them. Any confirmation still
    waiting for this chat is withdrawn, so the only button that works is the one on screen."""
    now = timezone.now()
    Pending.objects.filter(telegram_id=account.telegram_id, consumed_at__isnull=True).update(
        consumed_at=now
    )
    pending = Pending.objects.create(
        telegram_id=account.telegram_id,
        kind=kind,
        payload=payload,
        expires_at=now + CONFIRM_LIFETIME,
    )
    reply.send(
        f"{text}\n\n<i>Confirm within 10 minutes.</i>",
        [*(extra or []), [btn(yes, f"ok:{pending.pk}"), btn(no, f"no:{pending.pk}")]],
    )


def confirm_pressed(account: TelegramAccount, rest: str, reply: Reply, *, confirmed: bool) -> None:
    if not is_number(rest):
        return reply.answer("That button is out of date.")
    now = timezone.now()
    # Claimed in one statement: only one press can win, and only for the chat it was shown to.
    claimed = Pending.objects.filter(
        pk=int(rest),
        telegram_id=account.telegram_id,
        consumed_at__isnull=True,
        expires_at__gt=now,
    ).update(consumed_at=now)
    if not claimed:
        reply.answer("That has expired or was already used.", alert=True)
        reply.edit("This confirmation has expired.")
        return
    pending = Pending.objects.get(pk=int(rest))
    # A request waiting on its review is over now, whichever way its confirmation went.
    Conversation.objects.filter(telegram_id=account.telegram_id, state__review=True).delete()
    if not confirmed:
        return reply.edit("Cancelled.")
    if pending.kind == "unlink":
        linking.unlink(account, account.user, via_bot=True)
        return reply.edit("Disconnected. You can link again from your Profile page.")
    if pending.kind == "tool":
        return _run_tool(account, pending.payload, reply)
    reply.edit("That is not something I can do.")


LOAN_TOOLS = {"request_loan", "cancel_loan", "approve_loan", "reject_loan", "issue_loan"} | {
    "record_loan_return"
}


def _run_tool(account: TelegramAccount, payload: dict[str, Any], reply: Reply) -> None:
    tool, args = payload["tool"], payload["args"]
    outcome = principal.call(account, tool, **args)
    if not outcome.ok:
        reply.edit(f"✖ {esc(outcome.message)}")
        return
    reply.edit("✅ Done.")
    if tool in LOAN_TOOLS:
        reply.send(render.loan_card(outcome.data), render.loan_buttons(outcome.data))
    else:
        reply.send(render.entry_card(outcome.data), render.entry_buttons(outcome.data))


# --- Steps on a loan or storage entry, from its buttons ------------------------------------------
@dataclass(frozen=True)
class Step:
    tool: str
    label: str
    effect: str
    reason: str = ""  # the argument that holds a reason, when one is needed ("reason") or optional


STEPS: dict[tuple[str, str], Step] = {
    ("l", "approve"): Step(
        "approve_loan",
        "Approve",
        "This reserves the equipment and emails the borrower.",
    ),
    ("l", "reject"): Step(
        "reject_loan",
        "Reject",
        "The reason is emailed to the borrower as you write it.",
        reason="reason",
    ),
    ("l", "issue"): Step("issue_loan", "Hand over", "The equipment leaves the store room today."),
    ("l", "cancel"): Step("cancel_loan", "Cancel loan", "The people on the loan are told."),
    ("s", "approve"): Step("approve_storage_entry", "Approve", "The requester is emailed."),
    ("s", "reject"): Step(
        "reject_storage_entry",
        "Reject",
        "The reason is emailed to the requester as you write it.",
        reason="reason",
    ),
    ("s", "complete"): Step(
        "complete_storage_entry",
        "Mark as done",
        "This records that the items really went in or out, and changes what is stored.",
    ),
    ("s", "cancel"): Step(
        "cancel_storage_entry", "Cancel request", "The people on the request are told."
    ),
}
ACTION_FLAG = {"return": "record_return"}


def begin_action(account: TelegramAccount, kind: str, ident: int, verb: str, reply: Reply) -> None:
    """A button on a loan or entry was pressed. Check it is still possible, for this person, and
    start the step: a question for a reason, or straight to the confirmation."""
    if not account.allows_write:
        return reply.answer(NEED_ACT, alert=True)
    read = "get_loan" if kind == "l" else "get_storage_entry"
    found = principal.call(account, read, id=ident)
    if not found.ok:
        return reply.answer("I cannot find that, or you cannot see it.", alert=True)
    record = found.data
    if not (record.get("actions") or {}).get(ACTION_FLAG.get(verb, verb)):
        return reply.answer("That is not possible now.", alert=True)
    reference = record["reference"]
    if (kind, verb) == ("l", "return"):
        return start_return(account, record, reply)
    step = STEPS.get((kind, verb))
    if step is None:
        return reply.answer("That button is out of date.")
    reply.answer()
    if step.reason:
        Conversation.objects.update_or_create(
            telegram_id=account.telegram_id,
            defaults={
                "flow": "reason",
                "state": {"tool": step.tool, "id": ident, "ref": reference, "label": step.label},
                "expires_at": timezone.now() + CONVERSATION_LIFETIME,
            },
        )
        reply.send(
            f"Why are you rejecting <b>{esc(reference)}</b>? Reply with the reason. "
            f"{esc(step.effect)}\n\nSend /cancel to stop."
        )
        return
    # The person sees what they are about to change (borrower, items, dates), not only its number.
    card = render.loan_card(record) if kind == "l" else render.entry_card(record)
    ask_confirm(
        account,
        reply,
        kind="tool",
        payload={"tool": step.tool, "args": {"id": ident}},
        text=f"{step.label} <b>{esc(reference)}</b>? {esc(step.effect)}\n\n{card}",
        yes=f"✅ Yes, {step.label.lower()}",
        no="✖ No, go back",
    )


# --- Text answers --------------------------------------------------------------------------------
def on_text(account: TelegramAccount, text: str, reply: Reply) -> bool:
    """Plain text: the answer to what the bot last asked, if it asked. False when it did not."""
    conversation = Conversation.objects.filter(
        telegram_id=account.telegram_id, expires_at__gt=timezone.now()
    ).first()
    if conversation is None:
        return False
    if conversation.flow == "reason":
        return _reason(account, conversation, text, reply)
    if conversation.flow == "return":
        return on_return_text(account, conversation, text, reply)
    form = FORMS.get(conversation.flow)
    if form is None:
        conversation.delete()
        return False
    take(account, conversation, form, "text", text, reply)
    return True


def _reason(account: TelegramAccount, conversation: Conversation, text: str, reply: Reply) -> bool:
    state = conversation.state
    reason = " ".join(text.split())
    if len(reason) > MAX_TEXT:
        reply.send(f"That is too long: please keep it to {MAX_TEXT} characters or fewer.")
        return True
    conversation.delete()
    ask_confirm(
        account,
        reply,
        kind="tool",
        payload={"tool": state["tool"], "args": {"id": state["id"], "reason": reason}},
        text=(
            f"{esc(state['label'])} <b>{esc(state['ref'])}</b> with this reason?\n\n“{esc(reason)}”"
        ),
        yes=f"✅ Yes, {state['label'].lower()}",
        no="✖ No, go back",
    )
    return True


# --- Dates ---------------------------------------------------------------------------------------
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}


# The furthest ahead a date in a form may be. Nothing is booked years ahead, and an answer like
# `31/12/9999` would otherwise make the next question's buttons overflow `date`.
MAX_AHEAD = timedelta(days=730)


def parse_date(text: str, today: date) -> date | None:
    """A date as a person types it: `today`, `tomorrow`, `+3` (days), `2026-11-03`, `3 Nov`,
    `3 Nov 2026`, `3/11` or `3/11/2026` (day first). None if it is not one."""
    value = text.strip().lower()
    try:
        if value in ("today", "now"):
            return today
        if value == "tomorrow":
            return today + timedelta(days=1)
        if match := re.fullmatch(r"\+(\d{1,3})", value):
            return today + timedelta(days=int(match.group(1)))
        if match := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", value):
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if match := re.fullmatch(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?(?:\s+(\d{4}))?", value):
            month = _MONTHS.get(match.group(2))
            if month:
                return _year(today, int(match.group(1)), month, match.group(3))
        if match := re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", value):
            return _year(today, int(match.group(1)), int(match.group(2)), match.group(3))
    except (ValueError, OverflowError):
        return None
    return None


def _year(today: date, day: int, month: int, year: str | None) -> date:
    if year:
        return date(int(year), month, day)
    found = date(today.year, month, day)
    return found if found >= today else date(today.year + 1, month, day)


# --- Forms ---------------------------------------------------------------------------------------
Keyboard = list[list[dict[str, str]]]


@dataclass
class Field:
    """One question. `ask` returns the prompt; `take` stores an answer in `state['data']` (and
    returns None) or returns the complaint to show; `skip` says the question does not apply (or has
    already been answered by itself, like a person with only one committee)."""

    key: str
    ask: Callable[[TelegramAccount, dict[str, Any]], tuple[str, Keyboard]]
    take: Callable[[TelegramAccount, dict[str, Any], str, str], str | None]
    skip: Callable[[TelegramAccount, dict[str, Any]], bool] = lambda account, state: False
    limit: int | None = None  # a text question's longest answer (a test holds it to the tool's)


@dataclass
class Form:
    name: str
    title: str
    needs: tuple[str, ...]  # any one of these permissions
    fields: list[Field]
    summary: Callable[[dict[str, Any]], str]
    build: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]]


def _grid(buttons: list[dict[str, str]], width: int = 2) -> Keyboard:
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


def _today() -> date:
    return timezone.localdate()


def committees_for(account: TelegramAccount, manage: str) -> list[Committee]:
    """Who the person may ask for: any committee for those who manage, else their own."""
    active = Committee.objects.filter(is_active=True).order_by("name")
    if principal.can(account, manage):
        return list(active)
    return list(active.filter(pk__in=account.user.committee_ids))


def committee_field(manage: str) -> Field:
    def ask(account, state):
        choices = committees_for(account, manage)
        buttons = [btn(c.name, f"w:c:{c.pk}") for c in choices[:40]]
        return "Which committee is this for?", _grid(buttons)

    def take(account, state, kind, value):
        choices = {c.pk: c for c in committees_for(account, manage)}
        if kind == "c" and is_number(value) and int(value) in choices:
            chosen = choices[int(value)]
        else:
            matches = [c for c in choices.values() if value.strip().lower() in c.name.lower()]
            if len(matches) != 1:
                return "Pick one of the committees shown, or type part of its name."
            chosen = matches[0]
        state["data"]["committee_id"] = chosen.pk
        state["data"]["committee"] = chosen.name
        return None

    def skip(account, state):
        choices = committees_for(account, manage)
        if len(choices) == 1:
            state["data"]["committee_id"] = choices[0].pk
            state["data"]["committee"] = choices[0].name
            return True
        return False

    return Field("committee_id", ask, take, skip)


def date_field(
    key: str,
    prompt: str,
    buttons: Callable[[dict[str, Any]], list[tuple[str, int]]],
    *,
    optional: bool = False,
    when: Callable[[dict[str, Any]], bool] | None = None,
) -> Field:
    """A date, by button (days from today) or typed."""

    def ask(account, state):
        row = [btn(label, f"w:d:{days}") for label, days in buttons(state["data"])]
        if optional:
            row.append(btn("Skip", "w:s:"))
        return f"{prompt}\nOr type a date, such as <code>3 Nov</code>.", [row]

    def take(account, state, kind, value):
        if kind == "s":
            if not optional:
                return "A date is needed."
            state["data"][key] = None
            return None
        if kind == "d" and re.fullmatch(r"-?[0-9]{1,4}", value):
            chosen = _today() + timedelta(days=int(value))
        elif kind == "text":
            chosen = parse_date(value, _today())
        else:
            return "Use one of the buttons, or type a date."
        if chosen is None:
            return "I could not read that date. Try <code>3 Nov</code> or <code>2026-11-03</code>."
        if chosen < _today():
            return "That date has already passed."
        if chosen > _today() + MAX_AHEAD:
            # Also keeps the due-date buttons (days from today) far from `date.max`.
            return "That date is too far ahead. Choose one within two years."
        state["data"][key] = chosen.isoformat()
        return None

    return Field(
        key,
        ask,
        take,
        (lambda account, state: not when(state["data"])) if when else (lambda a, s: False),
    )


def text_field(
    key: str,
    prompt: str,
    *,
    default: Callable[[TelegramAccount], str] | None = None,
    optional: bool = False,
    limit: int = MAX_TEXT,
) -> Field:
    def ask(account, state):
        row = []
        if default:
            row.append(btn(f"Use “{default(account)[:40]}”", "w:u:"))
        if optional:
            row.append(btn("Skip", "w:s:"))
        return prompt, [row] if row else []

    def take(account, state, kind, value):
        if kind == "u" and default:
            state["data"][key] = default(account)[:limit]
            return None
        if kind == "s" and optional:
            state["data"][key] = ""
            return None
        if kind != "text":
            return "Please type an answer, or use the button."
        text = " ".join(value.split())
        if not text:
            return "Please type an answer."
        if len(text) > limit:
            return f"That is too long: please keep it to {limit} characters or fewer."
        state["data"][key] = text
        return None

    return Field(key, ask, take, limit=limit)


# --- The equipment lines of a loan request -------------------------------------------------------
def _lines_field() -> Field:
    def sub(state):
        s = state.setdefault("sub", {})
        s.setdefault("step", "search")
        return s

    def ask(account, state):
        s = sub(state)
        lines = state["data"].setdefault("lines", [])
        have = "".join(f"\n• {esc(x['name'])} × {x['qty']}" for x in lines)
        if s["step"] == "search":
            head = f"So far:{have}\n\n" if lines else ""
            return (
                f"{head}Which equipment do you need? Type a name, such as <code>table</code>.",
                [],
            )
        if s["step"] == "pick":
            buttons = [
                btn(f"{r['name']} ({r['available']})"[:60], f"w:i:{r['id']}") for r in s["results"]
            ]
            return "Which one? (the number is how many are available)", [[b] for b in buttons]
        if s["step"] == "qty":
            options = [n for n in (1, 2, 3, 5, 10) if n <= s["available"]]
            row = [btn(str(n), f"w:q:{n}") for n in options]
            return (
                f"How many <b>{esc(s['name'])}</b>? Up to {s['available']} are available. "
                "Tap or type a number.",
                [row],
            )
        return (
            f"Added.\n\nSo far:{have}",
            [[btn("➕ Add another item", "w:m:add"), btn("Continue ▶", "w:m:go")]],
        )

    def take(account, state, kind, value):
        s = sub(state)
        lines = state["data"].setdefault("lines", [])
        if s["step"] == "search" and kind == "text":
            found = principal.call(
                account, "search_inventory", q=value[:80], only_available=True, limit=8
            )
            if not found.ok:
                return esc(found.message)
            if not found.data["items"]:
                return "Nothing available matches that. Try another word."
            s.update(
                step="pick",
                results=[
                    {"id": r["id"], "name": r["name"], "available": r["available"]}
                    for r in found.data["items"]
                ],
            )
            return None
        if s["step"] == "pick" and kind == "i" and is_number(value):
            chosen = next((r for r in s["results"] if r["id"] == int(value)), None)
            if chosen is None:
                return "Pick one of the items shown."
            s.update(
                step="qty", item=chosen["id"], name=chosen["name"], available=chosen["available"]
            )
            return None
        if s["step"] == "qty" and kind in ("q", "text"):
            if not is_number(value.strip()) or not 1 <= int(value) <= s["available"]:
                return f"Send a number from 1 to {s['available']}."
            if len(lines) >= MAX_LINES:
                return f"A request can hold {MAX_LINES} items."
            lines.append({"item_id": s["item"], "qty": int(value), "name": s["name"]})
            s.clear()
            s["step"] = "more"
            return None
        if s["step"] == "more" and kind == "m":
            if value == "add":
                s.clear()
                s["step"] = "search"
            elif value == "go":
                state["data"]["lines_done"] = True
            return None
        return "Please use the buttons shown, or answer the question."

    return Field("lines_done", ask, take)


# --- Request a loan ------------------------------------------------------------------------------
def _loan_summary(data: dict[str, Any]) -> str:
    items = "\n".join(f"• {esc(x['name'])} × {x['qty']}" for x in data["lines"])
    rows = [
        f"<b>Loan request for {esc(data['committee'])}</b>",
        items,
        f"Collect from {esc(render.day(data['needed_from']))}, "
        f"due back {esc(render.day(data['due_date']))}",
        f"Contact: {esc(data['contact_name'])}",
    ]
    if data.get("purpose"):
        rows.append(f"Purpose: {esc(data['purpose'])}")
    rows.append("\nThis emails the Operations Support Committee, and you.")
    return "\n".join(rows)


def _loan_build(data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    args: dict[str, Any] = {
        "committee_id": data["committee_id"],
        "contact_name": data["contact_name"],
        "needed_from": data["needed_from"],
        "due_date": data["due_date"],
        "lines": [{"item_id": x["item_id"], "qty": x["qty"]} for x in data["lines"]],
    }
    if data.get("purpose"):
        args["purpose"] = data["purpose"]
    return "request_loan", args


def _usual_days() -> int:
    return SiteSettings.load().loan_default_days


LOAN_FORM = Form(
    name="loan",
    title="Request a loan",
    needs=("loans.request", "loans.manage"),
    fields=[
        committee_field("loans.manage"),
        _lines_field(),
        date_field(
            "needed_from",
            "When do you need it from?",
            lambda data: [("Today", 0), ("Tomorrow", 1), ("In a week", 7)],
        ),
        date_field(
            "due_date",
            "When will it be back?",
            lambda data: _due_options(data),
        ),
        text_field(
            "contact_name",
            "Who should we contact about this loan? Type a name, or use yours.",
            default=lambda account: account.user.display_name,
            limit=tool_limit("request_loan", "contact_name"),
        ),
        text_field("purpose", "What is it for? (optional)", optional=True),
    ],
    summary=_loan_summary,
    build=_loan_build,
)


def _due_options(data: dict[str, Any]) -> list[tuple[str, int]]:
    start = date.fromisoformat(data["needed_from"])
    base = (start - _today()).days
    usual = _usual_days()
    options = [
        (f"Usual ({usual} days)", base + usual),
        ("In a week", base + 7),
        ("In 2 weeks", base + 14),
    ]
    seen, unique = set(), []
    for label, days in options:
        if days not in seen:
            seen.add(days)
            unique.append((label, days))
    return unique


# --- Request storage -----------------------------------------------------------------------------
def _direction_field() -> Field:
    def ask(account, state):
        return "What do you want to do?", [
            [btn("Put items in", "w:t:put_in"), btn("Take items out", "w:t:took_out")]
        ]

    def take(account, state, kind, value):
        if kind == "t" and value in ("put_in", "took_out"):
            state["data"]["direction"] = value
            return None
        return "Use one of the buttons."

    return Field("direction", ask, take)


def _qty_field() -> Field:
    def ask(account, state):
        return "How many? Tap or type a number.", [
            [btn(str(n), f"w:q:{n}") for n in (1, 2, 3, 5, 10)]
        ]

    def take(account, state, kind, value):
        if kind not in ("q", "text") or not is_number(value.strip()):
            return "Send a whole number, at least 1."
        if not 1 <= int(value) <= 10_000:
            return "Send a whole number, at least 1."
        state["data"]["qty"] = int(value)
        return None

    return Field("qty", ask, take)


def _location_field() -> Field:
    def locations():
        return list(Location.objects.filter(is_active=True).order_by("name")[:40])

    def ask(account, state):
        return "Where in the store room?", _grid([btn(x.name, f"w:l:{x.pk}") for x in locations()])

    def take(account, state, kind, value):
        known = {x.pk: x for x in locations()}
        chosen = known.get(int(value)) if kind == "l" and is_number(value) else None
        if chosen is None:
            return "Pick one of the places shown."
        state["data"]["location_id"] = chosen.pk
        state["data"]["location"] = chosen.name
        return None

    return Field("location_id", ask, take)


def _storage_summary(data: dict[str, Any]) -> str:
    what = "Put in" if data["direction"] == "put_in" else "Take out"
    rows = [
        f"<b>Storage request for {esc(data['committee'])}</b>",
        f"{what}: {esc(data['name'])} × {data['qty']} at {esc(data['location'])}",
        f"Contact: {esc(data['contact_name'])}",
    ]
    if data.get("remove_by"):
        rows.append(f"Remove by {esc(render.day(data['remove_by']))}")
    if data.get("remarks"):
        rows.append(f"Remarks: {esc(data['remarks'])}")
    rows.append("\nThis emails the Operations Support Committee, and you.")
    return "\n".join(rows)


def _storage_build(data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    args: dict[str, Any] = {
        "committee_id": data["committee_id"],
        "direction": data["direction"],
        "name": data["name"],
        "qty": data["qty"],
        "location_id": data["location_id"],
        "contact_name": data["contact_name"],
    }
    if data.get("remove_by"):
        args["remove_by"] = data["remove_by"]
    if data.get("remarks"):
        args["remarks"] = data["remarks"]
    return "request_storage_entry", args


STORAGE_FORM = Form(
    name="storage",
    title="Request storage",
    needs=("storage.request", "storage.manage"),
    fields=[
        committee_field("storage.manage"),
        _direction_field(),
        text_field(
            "name",
            "What are the items called? Type the name.",
            limit=tool_limit("request_storage_entry", "name"),
        ),
        _qty_field(),
        _location_field(),
        date_field(
            "remove_by",
            "When will you take them out again? (optional)",
            lambda data: [("In a week", 7), ("In a month", 30)],
            optional=True,
            when=lambda data: data.get("direction") == "put_in",
        ),
        text_field(
            "contact_name",
            "Who should we contact about this? Type a name, or use yours.",
            default=lambda account: account.user.display_name,
            limit=tool_limit("request_storage_entry", "contact_name"),
        ),
        text_field("remarks", "Anything we should know? (optional)", optional=True),
    ],
    summary=_storage_summary,
    build=_storage_build,
)

FORMS: dict[str, Form] = {"loan": LOAN_FORM, "storage": STORAGE_FORM}


# --- Running a form ------------------------------------------------------------------------------
def start_request(account: TelegramAccount, reply: Reply) -> None:
    if not account.allows_write:
        return reply.send(NEED_ACT)
    buttons = []
    if principal.can(account, *LOAN_FORM.needs):
        buttons.append(btn("Borrow equipment", "w:f:loan"))
    if principal.can(account, *STORAGE_FORM.needs):
        buttons.append(btn("Store or collect items", "w:f:storage"))
    if not buttons:
        return reply.send("Your role does not let you make requests.")
    reply.send("What would you like to request?", [buttons])


def _begin(account: TelegramAccount, name: str, reply: Reply) -> None:
    form = FORMS[name]
    if not account.allows_write:
        return reply.send(NEED_ACT)
    if not principal.can(account, *form.needs):
        return reply.send("Your role does not let you make that request.")
    conversation, _ = Conversation.objects.update_or_create(
        telegram_id=account.telegram_id,
        defaults={
            "flow": name,
            "state": {"data": {}, "sub": {}},
            "expires_at": timezone.now() + CONVERSATION_LIFETIME,
        },
    )
    reply.send(f"<b>{esc(form.title)}</b>\nSend /cancel at any time to stop.")
    advance(account, conversation, form, reply)


def advance(account: TelegramAccount, conversation: Conversation, form: Form, reply: Reply) -> None:
    """Ask the next question, or, when everything is answered, ask for the confirmation."""
    state = conversation.state
    for current in form.fields:
        if current.key in state["data"] or current.skip(account, state):
            continue
        conversation.state = state
        conversation.expires_at = timezone.now() + CONVERSATION_LIFETIME
        conversation.save()
        text, keyboard = current.ask(account, state)
        reply.send(text, keyboard)
        return
    _review(account, conversation, form, reply)


# The words a review's change button uses, by question; a question not listed uses its key.
CHANGE_LABELS = {
    "committee_id": "Committee",
    "direction": "Put in or take out",
    "name": "Item name",
    "qty": "Quantity",
    "location_id": "Location",
    "lines_done": "Items",
    "needed_from": "Collect from",
    "due_date": "Due back",
    "remove_by": "Remove by",
    "contact_name": "Contact",
    "purpose": "Purpose",
    "remarks": "Remarks",
}
# What changing a question clears: a question may own more than its own key.
CHANGE_CLEARS = {
    "committee_id": ("committee_id", "committee"),
    "lines_done": ("lines_done", "lines"),
}


def _review(account: TelegramAccount, conversation: Conversation, form: Form, reply: Reply) -> None:
    """Every question is answered: show the whole request, with a button for each answer that can
    be changed, and the confirmation. The conversation is kept (flagged as a review) so a button can
    ask one question again; it ends when the confirmation is answered or cancelled."""
    state = conversation.state
    state["review"] = True
    conversation.state = state
    conversation.expires_at = timezone.now() + CONVERSATION_LIFETIME
    conversation.save()
    tool, args = form.build(state["data"])
    changes = [
        btn(f"✏ {CHANGE_LABELS.get(field.key, field.key)}", f"w:x:{index}")
        for index, field in enumerate(form.fields)
        if field.key in state["data"] and not field.skip(account, state)
    ]
    ask_confirm(
        account,
        reply,
        kind="tool",
        payload={"tool": tool, "args": args},
        text=f"{form.summary(state['data'])}\n\n<i>To change an answer, tap its button below.</i>",
        extra=_grid(changes),
        yes="✅ Send request",
        no="✖ Don't send",
    )


def _change(
    account: TelegramAccount, conversation: Conversation, form: Form, value: str, reply: Reply
) -> None:
    """A review's change button: ask that one question again, keeping every other answer."""
    state = conversation.state
    if not state.get("review") or not is_number(value) or int(value) >= len(form.fields):
        return reply.answer("That button is out of date.")
    field = form.fields[int(value)]
    if field.skip(account, state):  # not a question this person is asked (only one committee)
        return reply.answer("That cannot be changed.", alert=True)
    for key in CHANGE_CLEARS.get(field.key, (field.key,)):
        state["data"].pop(key, None)
    state.update(review=False, sub={})
    conversation.state = state
    conversation.expires_at = timezone.now() + CONVERSATION_LIFETIME
    conversation.save()
    reply.answer()
    advance(account, conversation, form, reply)


def take(
    account: TelegramAccount,
    conversation: Conversation,
    form: Form,
    kind: str,
    value: str,
    reply: Reply,
) -> None:
    state = conversation.state
    pending = next(
        (f for f in form.fields if f.key not in state["data"] and not f.skip(account, state)), None
    )
    if pending is None:
        if state.get("review"):  # the request is complete: only its buttons can move it on
            return reply.send("Use the buttons to send it or change an answer, or send /cancel.")
        conversation.delete()
        return reply.send("That is already done.")
    complaint = pending.take(account, state, kind, value)
    if complaint:
        conversation.state = state
        conversation.save()
        reply.send(complaint)
        text, keyboard = pending.ask(account, state)
        return reply.send(text, keyboard)
    conversation.state = state
    conversation.save()
    advance(account, conversation, form, reply)


def on_button(account: TelegramAccount, rest: str, reply: Reply) -> None:
    """A button inside a guided request: `f:<form>` starts one, anything else answers the
    question."""
    code, _, value = rest.partition(":")
    if code == "f":
        if value not in FORMS:
            return reply.answer("That button is out of date.")
        return _begin(account, value, reply)
    conversation = Conversation.objects.filter(
        telegram_id=account.telegram_id, expires_at__gt=timezone.now()
    ).first()
    if conversation is None:
        return reply.answer("That has expired. Send /request to start again.", alert=True)
    if conversation.flow == "return":
        return take_return(account, conversation, code, value, reply)
    form = FORMS.get(conversation.flow)
    if form is None:
        return reply.answer("That button is out of date.")
    if code == "x":  # a change button on the review
        return _change(account, conversation, form, value, reply)
    take(account, conversation, form, code, value, reply)


# --- Recording a return --------------------------------------------------------------------------
def start_return(account: TelegramAccount, loan: dict[str, Any], reply: Reply) -> None:
    lines = [x for x in loan["lines"] if x.get("outstanding")]
    if not lines:
        return reply.answer("Nothing is still out on that loan.", alert=True)
    Conversation.objects.update_or_create(
        telegram_id=account.telegram_id,
        defaults={
            "flow": "return",
            "state": {
                "loan": loan["id"],
                "ref": loan["reference"],
                "lines": [
                    {"id": x["id"], "name": x["item_name"], "out": x["outstanding"]} for x in lines
                ],
                "done": [],
                "step": "line",
            },
            "expires_at": timezone.now() + CONVERSATION_LIFETIME,
        },
    )
    reply.answer()
    conversation = Conversation.objects.get(telegram_id=account.telegram_id)
    _ask_return(account, conversation, reply)


def _conditions() -> list[Condition]:
    return list(Condition.objects.filter(is_active=True).order_by("name")[:20])


def _remaining(state: dict[str, Any], line: dict[str, Any]) -> int:
    """How many of `line` the form may still take: what is out, less what it already holds for
    the line. A line may be entered more than once, a different condition each time (2 good and
    1 damaged of 3 out), because the tool checks the entries for one line in turn, each against
    what is still out after the earlier ones (`loans.services.record_return`); what it refuses is
    more in all than is out, and that would lose the form at Confirm. So each entry is held to
    what the earlier ones left."""
    return line["out"] - sum(d["qty"] for d in state["done"] if d["line"] == line["id"])


def _ask_return(account: TelegramAccount, conversation: Conversation, reply: Reply) -> None:
    state = conversation.state
    got = "".join(
        f"\n• {esc(x['name'])} × {x['qty']} ({esc(x['condition'])})" for x in state["done"]
    )
    if state["step"] == "line":
        left = [(x, _remaining(state, x)) for x in state["lines"]]
        buttons = [
            [btn(f"{x['name']} (out: {more})"[:60], f"w:r:{x['id']}")] for x, more in left if more
        ]
        head = f"Recording a return for <b>{esc(state['ref'])}</b>."
        if got:
            head += f"\nSo far:{got}"
            buttons.append([btn("Done ▶", "w:z:")])
        question = (
            "Which item came back?"
            if any(more for _, more in left)
            else "Everything that was out is entered. Tap Done to review it."
        )
        reply.send(f"{head}\n{question}", buttons)
    elif state["step"] == "qty":
        line = next(x for x in state["lines"] if x["id"] == state["line"])
        more = _remaining(state, line)
        options = sorted({1, more})
        reply.send(
            f"How many <b>{esc(line['name'])}</b> came back? Up to {more}. Tap or type.",
            [[btn(("All " if n == more and n > 1 else "") + str(n), f"w:q:{n}") for n in options]],
        )
    else:
        buttons = [btn(c.name, f"w:k:{c.pk}") for c in _conditions()]
        reply.send("In what condition?", _grid(buttons))
    conversation.expires_at = timezone.now() + CONVERSATION_LIFETIME
    conversation.save()


def take_return(
    account: TelegramAccount, conversation: Conversation, code: str, value: str, reply: Reply
) -> None:
    state = conversation.state
    step = state["step"]
    if step == "line" and code == "r" and is_number(value):
        line = next((x for x in state["lines"] if x["id"] == int(value)), None)
        if line is None:
            pass
        elif _remaining(state, line) < 1:  # a stale or repeated button for a line that is all in
            reply.answer("Everything for that item is already entered.", alert=True)
        else:
            state.update(step="qty", line=line["id"])
    elif step == "line" and code == "z":
        if not state["done"]:
            return reply.answer("Choose an item first.", alert=True)
        conversation.delete()
        args = {
            "id": state["loan"],
            "returns": [
                {"line_id": x["line"], "qty": x["qty"], "condition_id": x["condition_id"]}
                for x in state["done"]
            ],
        }
        text = f"<b>Record return for {esc(state['ref'])}</b>\n" + "\n".join(
            f"• {esc(x['name'])} × {x['qty']} ({esc(x['condition'])})" for x in state["done"]
        )
        return ask_confirm(
            account,
            reply,
            kind="tool",
            payload={"tool": "record_loan_return", "args": args},
            text=text
            + "\n\nA damaged or lost condition changes the stock and tells the Operations "
            "Support Committee.",
        )
    elif step == "qty" and code == "q" and is_number(value):
        line = next(x for x in state["lines"] if x["id"] == state["line"])
        more = _remaining(state, line)
        if 1 <= int(value) <= more:
            state.update(step="condition", qty=int(value))
        else:
            entered = line["out"] - more
            held = f" ({entered} of the {line['out']} already entered)" if entered else ""
            reply.send(
                f"Only {more} of <b>{esc(line['name'])}</b> can still be entered{held}. "
                f"Send a number from 1 to {more}."
            )
    elif step == "condition" and code == "k" and is_number(value):
        condition = next((c for c in _conditions() if c.pk == int(value)), None)
        if condition is not None:
            line = next(x for x in state["lines"] if x["id"] == state["line"])
            state["done"].append(
                {
                    "line": line["id"],
                    "name": line["name"],
                    "qty": state["qty"],
                    "condition_id": condition.pk,
                    "condition": condition.name,
                }
            )
            state.update(step="line")
    conversation.state = state
    conversation.save()
    _ask_return(account, conversation, reply)


def on_return_text(
    account: TelegramAccount, conversation: Conversation, text: str, reply: Reply
) -> bool:
    """A typed quantity while recording a return."""
    if conversation.state["step"] == "qty" and is_number(text.strip()):
        take_return(account, conversation, "q", text.strip(), reply)
        return True
    reply.send("Please use the buttons, or send /cancel.")
    return True
