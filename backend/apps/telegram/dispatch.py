"""What the bot does with one update: the single place that decides who is talking and what to do.

The order is the security story.

1. **Who.** The Telegram id is looked up among linked accounts. An id that is not linked gets the
   linking handshake (`/start <token>`, `/link`) and, rate-limited, a few words of help: nothing is
   ever looked up for it. A linked person whose site account is no longer active is told so and
   nothing else.
2. **What they may do** is never decided here: every lookup and change goes through the MCP tools
   (`principal.call`), which apply the person's *current* role, their committees and the access they
   chose (read only until they switch on Read and act), validate, audit (as `Telegram: <id>`) and
   queue the same emails as the site. A button's data is only a request: it is checked again, as the
   person, when it is pressed, and a change needs a confirmation that is bound to this chat.
3. **What was said** is never run: text is matched against a fixed list of commands, and anything
   else is treated as an answer to the question the bot last asked, or ignored.
"""

import logging
import re
from collections.abc import Callable

from django.conf import settings
from django.utils import timezone

from apps.accounts.models import User
from apps.core.exceptions import DomainError
from apps.mcp import registry
from apps.notifications.catalog import CATEGORY_BY_KEY

from . import codes, flows, limits, linking, notify, principal, render
from .models import Conversation, Pending, TelegramAccount
from .render import Reply, btn, esc
from .updates import Incoming
from .util import is_number

logger = logging.getLogger(__name__)

HELP_LIMIT = 3  # help texts to an unlinked account per ten minutes; after that, silence
HELP_WINDOW = 10 * 60
PAGE = render.LINES_PER_PAGE


def handle(incoming: Incoming) -> Reply:
    reply = Reply(incoming.chat_id, incoming.callback_id, incoming.message_id)
    account = (
        TelegramAccount.objects.select_related("user__role")
        .filter(telegram_id=incoming.telegram_id)
        .first()
    )
    if incoming.kind == "member":
        _member(account, incoming)
    elif account is None:
        _unlinked(incoming, reply)
    elif not account.user.is_active:
        _inactive(incoming, reply)
    else:
        _linked(account, incoming, reply)
    return reply


# --- Not linked ----------------------------------------------------------------------------------
def _member(account: TelegramAccount | None, incoming: Incoming) -> None:
    """The person blocked or unblocked the bot: remember whether it may write to them."""
    if account is None:
        return
    reachable = incoming.member_status not in ("kicked", "left")
    if account.can_message != reachable:
        TelegramAccount.objects.filter(pk=account.pk).update(can_message=reachable)


def _site() -> str:
    return settings.PUBLIC_BASE_URL


def _unlinked(incoming: Incoming, reply: Reply) -> None:
    text = incoming.text.strip()
    command, _, argument = text.partition(" ")
    command = command.split("@")[0].lower()
    if incoming.kind == "message" and command == "/start" and argument.strip():
        return _handshake(incoming, argument.strip(), reply)
    if incoming.kind == "message" and command == "/link":
        return _bot_code(incoming, reply)
    # Anything else: a few words, a few times, then nothing.
    if limits.charge(f"help:{incoming.telegram_id}", HELP_LIMIT, window_seconds=HELP_WINDOW):
        return
    if incoming.kind == "callback":
        reply.answer("Link your account first.", alert=True)
        return
    reply.send(
        "I only work for people who have linked their Logistics Tracker account.\n\n"
        f"Sign in at {esc(_site())}, open your Profile and choose Telegram, "
        "or send /link here to get a code."
    )


def _handshake(incoming: Incoming, token: str, reply: Reply) -> None:
    bound = linking.bind_start_token(
        token, telegram_id=incoming.telegram_id, username=incoming.username
    )
    if bound.code:
        reply.send(
            f"Linking to the Logistics Tracker account of <b>{esc(bound.person)}</b>.\n\n"
            f"Your code is <code>{codes.show_code(bound.code)}</code>. Type it on the site within "
            "10 minutes.\n\nNever give this code to anyone. If you did not ask for this, ignore "
            "this message."
        )
    elif bound.problem == "linked":
        reply.send("This Telegram account is already linked to a Logistics Tracker account.")
    else:
        reply.send(
            "That link has expired or is not valid. Start again from Profile, then Telegram, "
            "on the site."
        )


def _bot_code(incoming: Incoming, reply: Reply) -> None:
    try:
        bound = linking.start_bot_link(telegram_id=incoming.telegram_id, username=incoming.username)
    except DomainError as exc:
        reply.send(esc(exc.message))
        return
    if bound.code:
        reply.send(
            f"Your code is <code>{codes.show_code(bound.code)}</code>.\n\nSign in at "
            f"{esc(_site())}, open your Profile, choose Telegram and type it there within 10 "
            "minutes.\n\nNever give this code to anyone, not even someone who says they are from "
            "the Operations Support Committee."
        )
    else:
        reply.send("This Telegram account is already linked to a Logistics Tracker account.")


def _inactive(incoming: Incoming, reply: Reply) -> None:
    if limits.charge(f"help:{incoming.telegram_id}", HELP_LIMIT, window_seconds=HELP_WINDOW):
        return
    if incoming.kind == "callback":
        reply.answer("This account is not active.", alert=True)
    else:
        reply.send(
            "Your Logistics Tracker account is not active, so I cannot help. Ask the "
            "Operations Support Committee."
        )


# --- Linked --------------------------------------------------------------------------------------
Command = Callable[[TelegramAccount, str, Reply], None]


def _linked(account: TelegramAccount, incoming: Incoming, reply: Reply) -> None:
    linking.sync_username(account, incoming.username)
    if not account.can_message:  # they have just written to the bot: they can be written to
        TelegramAccount.objects.filter(pk=account.pk).update(can_message=True)
    if incoming.kind == "callback":
        return _button(account, incoming, reply)
    text = incoming.text.strip()
    if not text:
        return
    if text.startswith("/"):
        command, _, argument = text.partition(" ")
        command = command.split("@")[0].lower()
        if command != "/cancel":  # any other command abandons a half-finished question
            Conversation.objects.filter(telegram_id=account.telegram_id).delete()
        run = COMMANDS.get(command)
        if run is None:
            _not_understood(account, reply)
        else:
            run(account, argument.strip(), reply)
        return
    if _argument_next(account, text, reply):  # what a command asked for, before anything else
        return
    if flows.on_text(account, text, reply):
        return
    bare = _bare_reference(text)
    if bare is not None:  # a reference typed on its own opens its record
        kind, selector = bare
        if kind == "l":
            return show_loan(account, selector, reply)
        return show_entry(account, selector, reply)
    _not_understood(account, reply)


def _button(account: TelegramAccount, incoming: Incoming, reply: Reply) -> None:
    kind, _, rest = incoming.text.partition(":")
    route = BUTTONS.get(kind)
    if route is None:
        reply.answer("That button is out of date.")
        return
    route(account, rest, reply)
    reply.answer()  # clears the spinner; a no-op if the route already answered


# --- Looking things up ---------------------------------------------------------------------------
def _refusal(account: TelegramAccount, outcome: principal.Outcome, reply: Reply) -> None:
    if outcome.forbidden:
        reply.send("Your role does not include that.")
    else:
        reply.send(esc(outcome.message or "That did not work."))


def _reference(argument: str, prefix: str) -> dict[str, object] | None:
    text = argument.strip().upper()
    match = re.fullmatch(rf"{prefix}-?(\d{{1,9}})", text)
    if match:
        return {"reference": f"{prefix}-{int(match.group(1)):05d}"}
    if re.fullmatch(r"\d{1,9}", text):
        return {"id": int(text)}
    return None


def _bare_reference(text: str) -> tuple[str, dict[str, object]] | None:
    """`LN-00001` or `ST-00001` typed on its own: a loan ("l") or a storage request ("s")."""
    match = re.fullmatch(r"(LN|ST)-?\d{1,9}", text.strip().upper())
    if match is None:
        return None
    selector = _reference(text, match.group(1))
    return ("l" if match.group(1) == "LN" else "s"), selector or {}


def _visible(account: TelegramAccount) -> set[str]:
    return {spec.name for spec in registry.visible_to(principal.TelegramPrincipal(account))}


def menu_keyboard(account: TelegramAccount) -> render.Keyboard:
    """The home screen's buttons: only what this person may do, as the commands would show it."""
    visible = _visible(account)
    buttons = []
    if "list_loans" in visible:
        buttons.append(btn("📋 My loans", "m:loans"))
    if "list_storage_entries" in visible:
        buttons.append(btn("📦 Storage", "m:storage"))
    if "search_inventory" in visible:
        buttons.append(btn("🔎 Find equipment", "m:find"))
    if "get_dashboard_summary" in visible:
        buttons.append(btn("📊 Needs attention", "m:dashboard"))
    if account.allows_write and visible & {"request_loan", "request_storage_entry"}:
        buttons.append(btn("📝 Request", "m:request"))
    return render.grid(buttons)


def _not_understood(account: TelegramAccount, reply: Reply) -> None:
    reply.send(
        "I did not understand that. Send /help to see what I can do.", menu_keyboard(account)
    )


def cmd_help(account: TelegramAccount, argument: str, reply: Reply) -> None:
    visible = _visible(account)
    lines = ["<b>Logistics Tracker</b>", ""]
    if "list_loans" in visible:
        lines += ["/loans – your open loans (<code>/loans overdue</code>, <code>/loans all</code>)"]
        lines += ["/loan LN-00001 – one loan"]
    if "list_storage_entries" in visible:
        lines += ["/storage – open storage requests", "/storage ST-00001 – one storage request"]
        lines += ["/stored – what is in the store room"]
    if "search_inventory" in visible:
        lines += ["/find table – look for equipment"]
    lines += [
        "/dashboard – what needs attention",
        "/me – who I think you are",
        "/menu – this list, with buttons",
    ]
    if account.allows_write and visible & {"request_loan", "request_storage_entry"}:
        lines += ["/request – ask for equipment or storage"]
    lines += ["/cancel – stop what we were doing", "/unlink – disconnect this Telegram account"]
    if not account.allows_write:
        lines += [
            "",
            "I can only look things up for you. To make requests and decisions from here, "
            "switch on <b>Read and act</b> on your Profile page.",
        ]
    reply.send("\n".join(lines), menu_keyboard(account))


def cmd_me(account: TelegramAccount, argument: str, reply: Reply) -> None:
    user: User = account.user
    committees = ", ".join(sorted(c.name for c in user.committees.all())) or "none"
    access = "Read and act" if account.allows_write else "Read only"
    reply.send(
        f"<b>{esc(user.display_name)}</b>\n{esc(user.email)}\n"
        f"Role: {esc(user.role.name)}\nCommittees: {esc(committees)}\n"
        f"Telegram access: <b>{access}</b>"
    )


def cmd_dashboard(account: TelegramAccount, argument: str, reply: Reply) -> None:
    outcome = principal.call(account, "get_dashboard_summary")
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    data = outcome.data
    lines = ["<b>What needs attention</b>"]
    if data.get("loans"):
        loans = data["loans"]
        lines += [
            f"Loan requests waiting: {loans['waiting']}",
            f"Approved, to hand over: {loans['to_hand_over']}",
            f"Loans out: {loans['out']} ({loans['overdue']} overdue, {loans['due_soon']} due soon)",
        ]
    if data.get("storage"):
        storage = data["storage"]
        lines += [
            f"Storage requests waiting: {storage['waiting']}",
            f"Stored: {storage['stored_qty']} items in {storage['stored_items']} lines"
            f" ({storage['past_removal']} past their removal date)",
        ]
    if data.get("inventory"):
        lines.append(f"Items low on stock: {data['inventory']['low_stock_count']}")
    reply.send("\n".join(lines))


FILTERS = {
    "open": {"open_only": True},
    "overdue": {"overdue_only": True},
    "all": {},
}


def _loan_list(account: TelegramAccount, flt: str, page: int, reply: Reply, *, edit: bool) -> None:
    outcome = principal.call(account, "list_loans", page=page, limit=PAGE, **FILTERS[flt])
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    rows = outcome.data["items"]
    title = {"open": "Open loans", "overdue": "Overdue loans", "all": "Loans"}[flt]
    if not rows:
        text = f"<b>{title}</b>\nNothing here."
        return reply.edit(text) if edit else reply.send(text)
    keyboard = [[btn(render.loan_button_label(r), f"v:l:{r['id']}")] for r in rows]
    keyboard.append(render.pager("l", page, outcome.data["has_more"], flt))
    keyboard.append([render.menu_button()])
    text = f"<b>{title}</b> ({outcome.data['total']})"
    reply.edit(text, keyboard) if edit else reply.send(text, keyboard)


def cmd_loans(account: TelegramAccount, argument: str, reply: Reply) -> None:
    flt = argument.lower() if argument.lower() in FILTERS else "open"
    _loan_list(account, flt, 1, reply, edit=False)


def show_loan(account: TelegramAccount, selector: dict, reply: Reply) -> None:
    outcome = principal.call(account, "get_loan", **selector)
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    loan = outcome.data
    reply.send(render.loan_card(loan), render.loan_buttons(loan))


def cmd_loan(account: TelegramAccount, argument: str, reply: Reply) -> None:
    selector = _reference(argument, "LN")
    if selector is None:
        if not argument:
            return ask_for_argument(
                account,
                "/loan",
                "Which loan? Send its reference, such as <code>LN-00001</code>.",
                reply,
            )
        return reply.send("Which loan? For example <code>/loan LN-00001</code>.")
    show_loan(account, selector, reply)


def _entry_list(account: TelegramAccount, flt: str, page: int, reply: Reply, *, edit: bool) -> None:
    args = {"open_only": True} if flt == "open" else {}
    outcome = principal.call(account, "list_storage_entries", page=page, limit=PAGE, **args)
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    rows = outcome.data["items"]
    title = "Open storage requests" if flt == "open" else "All storage requests"
    if not rows:
        text = f"<b>{title}</b>\nNothing here."
        return reply.edit(text) if edit else reply.send(text)
    keyboard = [[btn(render.entry_line(r)[:60], f"v:s:{r['id']}")] for r in rows]
    keyboard.append(render.pager("s", page, outcome.data["has_more"], flt))
    keyboard.append([render.menu_button()])
    text = f"<b>{title}</b> ({outcome.data['total']})"
    reply.edit(text, keyboard) if edit else reply.send(text, keyboard)


def cmd_storage(account: TelegramAccount, argument: str, reply: Reply) -> None:
    """The open storage requests, all of them with `all`, or one request with its reference."""
    if argument.strip().upper().startswith("ST"):
        selector = _reference(argument, "ST")
        if selector is not None:
            return show_entry(account, selector, reply)
    _entry_list(account, "all" if argument.lower() == "all" else "open", 1, reply, edit=False)


def show_entry(account: TelegramAccount, selector: dict, reply: Reply) -> None:
    outcome = principal.call(account, "get_storage_entry", **selector)
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    reply.send(render.entry_card(outcome.data), render.entry_buttons(outcome.data))


def cmd_entry(account: TelegramAccount, argument: str, reply: Reply) -> None:
    selector = _reference(argument, "ST")
    if selector is None:
        if not argument:
            return ask_for_argument(
                account,
                "/entry",
                "Which request? Send its reference, such as <code>ST-00001</code>.",
                reply,
            )
        return reply.send("Which request? For example <code>/entry ST-00001</code>.")
    show_entry(account, selector, reply)


def cmd_stored(account: TelegramAccount, argument: str, reply: Reply) -> None:
    args = {"q": argument[:80]} if argument else {}
    outcome = principal.call(account, "list_stored_items", limit=PAGE * 2, **args)
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    rows = outcome.data["items"]
    if not rows:
        return reply.send("Nothing is stored" + (" under that name." if argument else "."))
    body = "\n".join(esc(render.stored_line(r)) for r in rows)
    more = (
        "\n…and more. Narrow it with <code>/stored name</code>." if outcome.data["has_more"] else ""
    )
    reply.send(f"<b>In the store room</b> ({outcome.data['total']})\n{body}{more}")


def cmd_find(account: TelegramAccount, argument: str, reply: Reply) -> None:
    if not argument:
        return ask_for_argument(
            account,
            "/find",
            "What are you looking for? Send the name, or part of it, such as <code>table</code>.",
            reply,
        )
    search_equipment(account, argument, reply)


def ask_for_argument(account: TelegramAccount, command: str, prompt: str, reply: Reply) -> None:
    """A command that cannot work without something, sent without it, waits for the next message:
    that message is its argument, whatever it looks like (a reference too)."""
    Conversation.objects.update_or_create(
        telegram_id=account.telegram_id,
        defaults={
            "flow": "argument",
            "state": {"command": command},
            "expires_at": timezone.now() + flows.CONVERSATION_LIFETIME,
        },
    )
    reply.send(f"{prompt} Send /cancel to stop.")


def _argument_next(account: TelegramAccount, text: str, reply: Reply) -> bool:
    waiting = Conversation.objects.filter(
        telegram_id=account.telegram_id, flow="argument", expires_at__gt=timezone.now()
    ).first()
    if waiting is None:
        return False
    command = waiting.state.get("command", "")
    waiting.delete()
    run = COMMANDS.get(command)
    if run is None:
        _not_understood(account, reply)
    else:
        run(account, text, reply)
    return True


def search_equipment(account: TelegramAccount, query: str, reply: Reply) -> None:
    outcome = principal.call(account, "search_inventory", q=query[:80], limit=PAGE)
    if not outcome.ok:
        return _refusal(account, outcome, reply)
    rows = outcome.data["items"]
    if not rows:
        return reply.send("No equipment matches that.")
    body = "\n".join(f"• {esc(render.item_line(r))}" for r in rows)
    more = "\n…and more. Be more specific." if outcome.data["has_more"] else ""
    reply.send(f"<b>Equipment</b> ({outcome.data['total']})\n{body}{more}")


# --- Ending the link, and stopping a conversation ------------------------------------------------
def cmd_unlink(account: TelegramAccount, argument: str, reply: Reply) -> None:
    flows.ask_confirm(
        account,
        reply,
        kind="unlink",
        payload={},
        text="Disconnect this Telegram account from Logistics Tracker? I will stop answering it "
        "and stop sending it notifications. You can link again from your Profile page.",
        yes="✅ Yes, disconnect",
        no="✖ No, stay linked",
    )


def cmd_cancel(account: TelegramAccount, argument: str, reply: Reply) -> None:
    gone, _ = Conversation.objects.filter(telegram_id=account.telegram_id).delete()
    Pending.objects.filter(telegram_id=account.telegram_id, consumed_at__isnull=True).update(
        consumed_at=timezone.now()
    )
    reply.send("Stopped." if gone else "Nothing to stop.")


def cmd_link(account: TelegramAccount, argument: str, reply: Reply) -> None:
    reply.send("This Telegram account is already linked. Send /unlink to disconnect it.")


def cmd_request(account: TelegramAccount, argument: str, reply: Reply) -> None:
    flows.start_request(account, reply)


# The list Telegram offers when someone types "/" (`telegram_webhook commands set` sends it).
# Each name is a command in COMMANDS: a test holds the two in step, and checks the lengths allowed.
BOT_COMMANDS: tuple[tuple[str, str], ...] = (
    ("menu", "Show the menu, with buttons"),
    ("loans", "Your open loans"),
    ("loan", "One loan, for example /loan LN-00001"),
    ("storage", "Open storage requests"),
    ("stored", "What is in the store room"),
    ("find", "Look for equipment, for example /find table"),
    ("dashboard", "What needs attention"),
    ("request", "Ask for equipment or storage"),
    ("me", "Who I think you are"),
    ("cancel", "Stop what you were doing"),
    ("unlink", "Disconnect this Telegram account"),
    ("help", "What I can do"),
)

COMMANDS: dict[str, Command] = {
    "/start": cmd_help,
    "/help": cmd_help,
    "/menu": cmd_help,
    "/me": cmd_me,
    "/dashboard": cmd_dashboard,
    "/loans": cmd_loans,
    "/loan": cmd_loan,
    "/storage": cmd_storage,
    "/entry": cmd_entry,
    "/stored": cmd_stored,
    "/find": cmd_find,
    "/request": cmd_request,
    "/unlink": cmd_unlink,
    "/cancel": cmd_cancel,
    "/link": cmd_link,
}


# --- Buttons -------------------------------------------------------------------------------------
def _button_view(account: TelegramAccount, rest: str, reply: Reply) -> None:
    kind, _, ident = rest.partition(":")
    if not is_number(ident):
        return reply.answer("That button is out of date.")
    if kind == "l":
        show_loan(account, {"id": int(ident)}, reply)
    elif kind == "s":
        show_entry(account, {"id": int(ident)}, reply)


def _button_page(account: TelegramAccount, rest: str, reply: Reply) -> None:
    kind, _, tail = rest.partition(":")
    page_text, _, flt = tail.partition(":")
    if not is_number(page_text) or int(page_text) < 1:
        return reply.answer("That button is out of date.")
    page = min(int(page_text), 1000)
    if kind == "l":
        _loan_list(account, flt if flt in FILTERS else "open", page, reply, edit=True)
    elif kind == "s":
        _entry_list(account, "all" if flt == "all" else "open", page, reply, edit=True)


def _button_act(account: TelegramAccount, rest: str, reply: Reply) -> None:
    kind, _, tail = rest.partition(":")
    ident, _, verb = tail.partition(":")
    if kind not in ("l", "s") or not is_number(ident) or not verb:
        return reply.answer("That button is out of date.")
    flows.begin_action(account, kind, int(ident), verb, reply)


def _button_confirm(account: TelegramAccount, rest: str, reply: Reply) -> None:
    flows.confirm_pressed(account, rest, reply, confirmed=True)


def _button_decline(account: TelegramAccount, rest: str, reply: Reply) -> None:
    flows.confirm_pressed(account, rest, reply, confirmed=False)


def _button_wizard(account: TelegramAccount, rest: str, reply: Reply) -> None:
    flows.on_button(account, rest, reply)


def _button_menu(account: TelegramAccount, rest: str, reply: Reply) -> None:
    """The home screen's buttons. Each does what its command does, and is checked the same way."""
    Conversation.objects.filter(telegram_id=account.telegram_id).delete()  # as a command does
    if rest == "home":
        return cmd_help(account, "", reply)
    if rest == "loans":
        return _loan_list(account, "open", 1, reply, edit=False)
    if rest == "storage":
        return _entry_list(account, "open", 1, reply, edit=False)
    if rest == "find":
        return cmd_find(account, "", reply)
    if rest == "dashboard":
        return cmd_dashboard(account, "", reply)
    if rest == "request":
        return flows.start_request(account, reply)
    if rest == "access":  # from the message that says the account is linked
        return reply.send(
            "Read and act is your choice, on your Profile page on the site: open Profile, find the "
            "Telegram card and choose <b>Read and act</b>. Until you do, I can only look things up "
            "for you. You can change it back there at any time."
        )
    reply.answer("That button is out of date.")


def _button_kind(account: TelegramAccount, rest: str, reply: Reply) -> None:
    """A notification's "Turn off", or its "Turn back on": that kind of message, on Telegram only.
    Email is not touched, and the choice is the same one Settings shows."""
    action, _, key = rest.partition(":")
    if action not in ("off", "on") or key not in CATEGORY_BY_KEY:
        return reply.answer("That button is out of date.")
    try:
        notify.set_preferences(account.user, {key: action == "on"})
    except ValueError:  # not a kind this person is offered (their role has changed)
        return reply.answer("You are not offered that kind of message.", alert=True)
    label = esc(CATEGORY_BY_KEY[key].label)
    if action == "off":
        return reply.send(
            f"Switched off on Telegram: <b>{label}</b>. Email is not changed; Settings still "
            "decides that.",
            [[btn("🔔 Turn back on", f"q:on:{key}")]],
        )
    reply.send(f"Switched on again on Telegram: <b>{label}</b>.")


BUTTONS: dict[str, Command] = {
    "v": _button_view,
    "p": _button_page,
    "a": _button_act,
    "ok": _button_confirm,
    "no": _button_decline,
    "w": _button_wizard,
    "m": _button_menu,
    "q": _button_kind,
}
