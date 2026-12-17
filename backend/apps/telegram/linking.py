"""Linking a Telegram account to a person: all the rules, so the REST API, the Telegram login and
the bot cannot disagree.

There are three ways in and they end in the same place, `link_account`:

* **A code the bot sends, started on the site.** The person asks for a link (`start_site_link`),
  opens it and presses Start; the bot hands the token to `bind_start_token`, which fixes the
  Telegram account to the challenge and returns a code for the bot to send; the person types the
  code on the site (`verify_code`), is shown *which* Telegram account it was and confirms
  (`confirm_link`).
* **A code the bot gives, started in Telegram.** The person sends `/link` (`start_bot_link`); the
  bot returns a code; the person types it on their Profile page, where the same two steps follow.
* **Telegram login** (`oidc.py`), which proves the account by Telegram's own sign-in and calls
  `link_account` directly.

Two people can never share one Telegram account and one person can never have two. The identity that
counts is the numeric Telegram id; the username is only what Telegram last said (`sync_username`).
The typed handle (`User.telegram`) is *verified* exactly while it equals the linked account's
username (`handle_state`): it stays editable, and editing it just makes it unverified again.
"""

import html
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps import audit
from apps.accounts.contacts import is_valid_telegram_handle
from apps.accounts.models import TokenScope, User
from apps.core.exceptions import Conflict, DomainError

from . import codes, limits, outbox
from .models import (
    Conversation,
    LinkChallenge,
    LinkMethod,
    Pending,
    TelegramAccount,
    TelegramMessage,
)
from .render import btn

logger = logging.getLogger(__name__)

CODE_LIFETIME = timedelta(minutes=10)
MAX_WRONG_CODES = 5
# Someone typing codes into the site: at most this many tries per fifteen minutes in all, whichever
# challenge they are for, so a code that is looked up by its value cannot be guessed.
CODE_TRIES = 10
CODE_TRIES_WINDOW = 15 * 60
# Asking for a link, on the site or in the chat, is cheap but not free.
START_LIMIT = 5
START_WINDOW = 10 * 60

HandleState = Literal["none", "unverified", "verified", "mismatch"]


# --- Small helpers -------------------------------------------------------------------------------
def require_enabled() -> None:
    if not settings.TELEGRAM_ENABLED:
        raise DomainError(
            "Linking Telegram is not switched on for this site.", "telegram_disabled", 409
        )


def clean_username(raw: str | None) -> str:
    """The username Telegram sent, without the @, or blank if there is none or it is not one we
    could ever have typed (so a strange value cannot land in a handle)."""
    value = (raw or "").strip().lstrip("@")
    return value if value and is_valid_telegram_handle(f"@{value}") else ""


def _handle(username: str) -> str:
    return f"@{username}" if username else ""


def _same_handle(typed: str, username: str) -> bool:
    return bool(typed) and bool(username) and typed.lower() == _handle(username).lower()


def handle_state(user: User, account: TelegramAccount | None) -> HandleState:
    """Where the typed handle stands against the linked account: `verified` only while it equals
    the account's username; `mismatch` when both exist and differ; `unverified` when a handle is
    typed and there is nothing to check it against; `none` when blank."""
    if not user.telegram:
        return "none"
    if account is None or not account.username:
        return "unverified"
    return "verified" if _same_handle(user.telegram, account.username) else "mismatch"


def account_for(user: User) -> TelegramAccount | None:
    return TelegramAccount.objects.filter(user=user).first()


def _enforce(key: str, limit: int, window: int, message: str) -> None:
    wait = limits.charge(key, limit, window_seconds=window)
    if wait is not None:
        raise DomainError(f"{message} Try again in {wait} seconds.", "rate_limited", 429)


def notify(
    chat_id: int,
    text: str,
    *,
    event: str,
    user: User | None = None,
    buttons: list[list[dict[str, str]]] | None = None,
) -> None:
    """A message about the link itself, queued so it goes out with the worker's next pass."""
    outbox.queue(chat_id, text, event=event, user=user, buttons=buttons)


# --- Starting a code link ------------------------------------------------------------------------
@dataclass(frozen=True)
class SiteLink:
    token: str
    deep_link: str
    expires_at: object


def deep_link(token: str) -> str:
    return f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start={token}"


def start_site_link(user: User) -> SiteLink:
    """The person is signed in and wants a link: make a challenge and the `t.me` address that
    carries its token. An earlier unfinished challenge of theirs is replaced."""
    require_enabled()
    if not settings.TELEGRAM_BOT_USERNAME:
        raise DomainError("The bot's username is not set up on this site.", "bot_not_set_up", 409)
    _enforce(f"start:user:{user.pk}", START_LIMIT, START_WINDOW, "You have asked for a link often.")
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if account_for(user) is not None:
            raise Conflict("Telegram is already linked. Unlink it first to link another.", "linked")
        LinkChallenge.objects.filter(
            user=user, origin=LinkChallenge.Origin.SITE, consumed_at__isnull=True
        ).delete()
        token = codes.new_start_token()
        challenge = LinkChallenge.objects.create(
            origin=LinkChallenge.Origin.SITE,
            user=user,
            start_token_hash=codes.digest("start", token),
            expires_at=timezone.now() + CODE_LIFETIME,
        )
    return SiteLink(token=token, deep_link=deep_link(token), expires_at=challenge.expires_at)


@dataclass(frozen=True)
class Bound:
    """What the bot is told after a `/start <token>`: send `code` to this chat, or say `problem`."""

    code: str | None = None
    person: str = ""
    problem: Literal["invalid", "linked", "taken", ""] = ""


def bind_start_token(token: str, *, telegram_id: int, username: str) -> Bound:
    """The bot saw `/start <token>` from `telegram_id`. If the token is a live site challenge, fix
    this Telegram account to it and return the code to send. Pressing Start again with the same
    token from the same account gives a new code (the old one stops working); from another account
    it is refused, so a link that was forwarded cannot be taken over."""
    with transaction.atomic():
        challenge = (
            LinkChallenge.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(
                start_token_hash=codes.digest("start", token),
                origin=LinkChallenge.Origin.SITE,
                consumed_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .first()
        )
        if challenge is None or challenge.user is None or not challenge.user.is_active:
            return Bound(problem="invalid")
        if challenge.telegram_id not in (None, telegram_id):
            return Bound(problem="invalid")
        if TelegramAccount.objects.filter(telegram_id=telegram_id).exists():
            return Bound(problem="linked")
        code = codes.new_code()
        challenge.telegram_id = telegram_id
        challenge.telegram_username = clean_username(username)
        challenge.code_hash = codes.digest("code", f"{challenge.pk}:{code}")
        challenge.attempts = 0
        challenge.save()
    return Bound(code=code, person=challenge.user.display_name)


def start_bot_link(*, telegram_id: int, username: str) -> Bound:
    """The bot saw `/link`: make a challenge for this Telegram account and return its code. Earlier
    unfinished ones of the same account are dropped, so there is one live code per account."""
    _enforce(
        f"start:chat:{telegram_id}", START_LIMIT, START_WINDOW, "You have asked for a code often."
    )
    with transaction.atomic():
        if TelegramAccount.objects.filter(telegram_id=telegram_id).exists():
            return Bound(problem="linked")
        LinkChallenge.objects.filter(
            origin=LinkChallenge.Origin.BOT, telegram_id=telegram_id, consumed_at__isnull=True
        ).delete()
        for _ in range(5):  # codes are looked up by value, so no two live ones may be alike
            code = codes.new_code()
            digest = codes.digest("code", f"bot:{code}")
            if not LinkChallenge.objects.filter(
                code_hash=digest, consumed_at__isnull=True, expires_at__gt=timezone.now()
            ).exists():
                break
        else:  # pragma: no cover  (five collisions in a hundred million)
            raise DomainError("Try again in a moment.", "busy", 503)
        LinkChallenge.objects.create(
            origin=LinkChallenge.Origin.BOT,
            telegram_id=telegram_id,
            telegram_username=clean_username(username),
            code_hash=digest,
            expires_at=timezone.now() + CODE_LIFETIME,
        )
    return Bound(code=code)


# --- Typing the code on the site -----------------------------------------------------------------
@dataclass(frozen=True)
class Preview:
    """Which Telegram account a verified code belongs to, shown before the person confirms."""

    username: str
    origin: str


def verify_code(user: User, typed: str) -> Preview:
    """Check a code the person typed on the site. A right code marks the challenge as verified (and
    for a code that came from `/link`, claims it for this person) and says which Telegram account it
    is; nothing is linked until `confirm_link`. Five wrong guesses end a site challenge; ten tries
    in fifteen minutes stop any more being counted."""
    require_enabled()
    _enforce(
        f"code:user:{user.pk}", CODE_TRIES, CODE_TRIES_WINDOW, "You have tried too many codes."
    )
    code = codes.clean_code(typed)
    wrong = DomainError("That code is wrong or has expired.", "invalid_code")
    if code is None:
        raise wrong
    now = timezone.now()
    # The outcome is settled inside the transaction and raised after it: raising from inside would
    # roll back the very count of wrong guesses that is the point of the limit.
    outcome: Preview | None = None
    ended = False
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if account_for(user) is not None:
            raise Conflict("Telegram is already linked. Unlink it first to link another.", "linked")
        site = (
            LinkChallenge.objects.select_for_update()
            .filter(
                user=user,
                origin=LinkChallenge.Origin.SITE,
                consumed_at__isnull=True,
                expires_at__gt=now,
                telegram_id__isnull=False,
            )
            .first()
        )
        from_bot = None
        if site is not None and codes.same(
            site.code_hash, codes.digest("code", f"{site.pk}:{code}")
        ):
            site.verified_at = now
            site.save(update_fields=["verified_at", "updated_at"])
            outcome = Preview(site.telegram_username, "site")
        else:
            from_bot = (
                LinkChallenge.objects.select_for_update()
                .filter(
                    origin=LinkChallenge.Origin.BOT,
                    code_hash=codes.digest("code", f"bot:{code}"),
                    consumed_at__isnull=True,
                    expires_at__gt=now,
                    user__isnull=True,
                )
                .first()
            )
        if outcome is None and from_bot is not None:
            LinkChallenge.objects.filter(user=user, origin=LinkChallenge.Origin.BOT).delete()
            from_bot.user = user
            from_bot.verified_at = now
            from_bot.save(update_fields=["user", "verified_at", "updated_at"])
            outcome = Preview(from_bot.telegram_username, "bot")
        if outcome is None and site is not None:
            site.attempts += 1
            if site.attempts >= MAX_WRONG_CODES:
                site.delete()
                ended = True
            else:
                site.save(update_fields=["attempts", "updated_at"])
    if outcome is not None:
        return outcome
    if ended:
        raise DomainError("Too many wrong codes. Start again to get a new one.", "challenge_ended")
    raise wrong


@dataclass(frozen=True)
class Linked:
    account: TelegramAccount
    handle: Literal["filled", "matches", "mismatch", "none"]


def confirm_link(user: User) -> Linked:
    """The person has seen which Telegram account the code belongs to and confirms it."""
    require_enabled()
    now = timezone.now()
    with transaction.atomic():
        challenge = (
            LinkChallenge.objects.select_for_update()
            .filter(
                user=user,
                consumed_at__isnull=True,
                expires_at__gt=now,
                verified_at__isnull=False,
                telegram_id__isnull=False,
            )
            .order_by("-verified_at")
            .first()
        )
        if challenge is None:
            raise DomainError(
                "There is no code waiting to be confirmed. Start again.", "no_challenge"
            )
        method = LinkMethod.OTP_SITE if challenge.origin == "site" else LinkMethod.OTP_BOT
        linked = link_account(
            user,
            telegram_id=challenge.telegram_id,
            username=challenge.telegram_username,
            method=method,
        )
        # Burned, along with anything else the person had started.
        LinkChallenge.objects.filter(user=user).delete()
    return linked


# --- The link itself -----------------------------------------------------------------------------
def link_account(user: User, *, telegram_id: int, username: str, method: str) -> Linked:
    """Tie `telegram_id` to `user`. One account each way: either already being linked is a conflict.
    A blank handle is filled in from the username, a matching one is left (it is now verified), and
    a different one is left alone and reported as a `mismatch` for the person to settle."""
    username = clean_username(username)
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if not user.is_active:
            raise DomainError("This account is not active.", "inactive", 403)
        if TelegramAccount.objects.filter(user=user).exists():
            raise Conflict("Telegram is already linked. Unlink it first to link another.", "linked")
        if TelegramAccount.objects.filter(telegram_id=telegram_id).exists():
            raise Conflict(
                "That Telegram account is already linked to someone else. Unlink it there "
                "first, or ask the Operations Support Committee.",
                "telegram_taken",
            )
        try:
            with transaction.atomic():
                account = TelegramAccount.objects.create(
                    user=user,
                    telegram_id=telegram_id,
                    username=username,
                    method=method,
                    access=TokenScope.READ,
                    last_seen_at=timezone.now(),
                )
        except IntegrityError:  # two requests raced for the same account
            raise Conflict("That Telegram account was just linked.", "telegram_taken") from None
        handle = _reconcile_handle(user, username)
        audit.record(
            user,
            "telegram.linked",
            account,
            f"Linked Telegram {_handle(username) or '(no username)'}",
            {"method": [None, method], "username": [None, username]},
        )
    notify(
        telegram_id,
        (
            "✅ <b>Linked.</b> This chat is now connected to "
            f"<b>{html.escape(user.display_name)}</b> on Logistics Tracker.\n\n"
            "The bot can look things up for you, and nothing more until you switch on "
            "<b>Read and act</b> on your Profile page. If this was not you, send /unlink."
        ),
        event="telegram.linked",
        user=user,
        buttons=[
            [btn("📋 Open the menu", "m:home")],
            [btn("🔓 How do I switch on Read and act?", "m:access")],
        ],
    )
    return Linked(account, handle)


def _reconcile_handle(
    user: User, username: str
) -> Literal["filled", "matches", "mismatch", "none"]:
    if not username:
        return "none"
    if not user.telegram:
        _set_handle(user, _handle(username), "Filled in from the linked Telegram account")
        return "filled"
    if _same_handle(user.telegram, username):
        if user.telegram != _handle(username):  # the same name in other capitals: use Telegram's
            _set_handle(user, _handle(username), "Matched to the linked Telegram account")
        return "matches"
    return "mismatch"


def _set_handle(user: User, handle: str, summary: str) -> None:
    before = user.telegram
    if before == handle:
        return
    user.telegram = handle
    user.save(update_fields=["telegram", "updated_at"])
    audit.record(user, "profile.updated", user, summary, {"telegram": [before, handle]})


def choose_handle(user: User, choice: Literal["telegram", "keep"]) -> HandleState:
    """Settle a `mismatch`: `telegram` replaces the typed handle with the account's username (which
    then shows as verified), `keep` leaves it as typed (unverified). Either way the link stands."""
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        account = account_for(user)
        if account is None:
            raise DomainError("Telegram is not linked.", "not_linked", 409)
        if choice == "telegram":
            if not account.username:
                raise DomainError(
                    "That Telegram account has no username to use.", "no_username", 409
                )
            _set_handle(user, _handle(account.username), "Took the handle from Telegram")
        return handle_state(user, account)


# --- Following the person around ------------------------------------------------------------------
def sync_username(account: TelegramAccount, username: str) -> None:
    """The bot just heard from this account, and Telegram says its username is `username` (people
    rename themselves). Keep the cache current, and let a verified handle follow it."""
    username = clean_username(username)
    now = timezone.now()
    if username == account.username:
        # `last_seen_at` is a display field: touch it at most once a minute.
        if account.last_seen_at is None or now - account.last_seen_at > timedelta(minutes=1):
            TelegramAccount.objects.filter(pk=account.pk).update(last_seen_at=now)
        return
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=account.user_id)
        was_verified = _same_handle(user.telegram, account.username)
        TelegramAccount.objects.filter(pk=account.pk).update(username=username, last_seen_at=now)
        account.username = username
        if was_verified and username:
            _set_handle(user, _handle(username), "Followed the linked Telegram account's new name")


# --- Choosing what the bot may do, and ending the link -------------------------------------------
def set_access(user: User, access: str) -> TelegramAccount:
    if access not in TokenScope.values:
        raise DomainError("Choose read or read_write.", "invalid_access")
    with transaction.atomic():
        account = TelegramAccount.objects.select_for_update().filter(user=user).first()
        if account is None:
            raise DomainError("Telegram is not linked.", "not_linked", 409)
        if account.access == access:
            return account
        before = account.access
        account.access = access
        account.save(update_fields=["access", "updated_at"])
        audit.record(
            user,
            "telegram.access_changed",
            account,
            f"Telegram access set to {TokenScope(access).label}",
            {"access": [before, access]},
        )
    notify(
        account.telegram_id,
        (
            "⚠️ The bot may now <b>change things</b> for you (Read and act), asking you to confirm "
            "each change."
            if access == TokenScope.READ_WRITE
            else "The bot is now <b>read only</b> for you."
        )
        + " This was set on the Logistics Tracker site.",
        event="telegram.access_changed",
        user=user,
    )
    return account


def unlink(account: TelegramAccount, actor: User, *, via_bot: bool = False) -> None:
    """End a link: by the person (on the site or with `/unlink`), or by an administrator. What was
    still waiting for this chat is cancelled, and the chat is told it was unlinked, except when the
    person did it with `/unlink` (`via_bot`): the confirmation card in that chat already says so."""
    with transaction.atomic():
        account = (
            TelegramAccount.objects.select_for_update().select_related("user").get(pk=account.pk)
        )
        user, chat_id, pk = account.user, account.telegram_id, account.pk
        TelegramMessage.objects.filter(
            chat_id=chat_id, status=TelegramMessage.Status.PENDING
        ).update(status=TelegramMessage.Status.CANCELLED)
        Pending.objects.filter(telegram_id=chat_id).delete()
        Conversation.objects.filter(telegram_id=chat_id).delete()
        LinkChallenge.objects.filter(user=user).delete()
        account.delete()
        by = "the person" if actor.pk == user.pk else actor.email
        where = ", in Telegram" if via_bot else ""
        audit.record(
            actor,
            "telegram.unlinked",
            entity_type="telegramaccount",
            entity_id=pk,
            summary=f"Unlinked Telegram of {user.email} (by {by}{where})",
        )
    if via_bot:
        return
    notify(
        chat_id,
        "This Telegram account is no longer linked to Logistics Tracker."
        + ("" if actor.pk == user.pk else " An administrator ended the link."),
        event="telegram.unlinked",
        user=user,
    )
