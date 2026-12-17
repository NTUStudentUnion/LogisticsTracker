"""Point the Telegram bot's webhook at this site, look at it, or take it away.

    python manage.py telegram_webhook set [--drop-pending] [--max-connections N] [--allow-http]
    python manage.py telegram_webhook info
    python manage.py telegram_webhook delete [--drop-pending]
    python manage.py telegram_webhook commands set|show

**Run it from the operator's side**: from your own machine or a one-off container with
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` and `PUBLIC_BASE_URL` in its environment (the same
values the web service has). It is **not** a Cloud Run job and is not given to one, so that no job
holds the webhook secret or needs the bot token for this.

`set` calls `setWebhook` with this site's address (`PUBLIC_BASE_URL` plus `/api/telegram/webhook`),
the webhook secret as `secret_token` (Telegram then sends it back in a header with every update, and
the site checks it), only the update types the bot handles, and a small number of simultaneous
connections. **A bot has one webhook at a time**: this replaces the one Telegram Serverless manages,
and `npx tgcloud webhook sync` (`telegram-bot/README.md`) puts that one back.

`commands set` tells Telegram the list of commands it shows when someone types `/`
(`dispatch.BOT_COMMANDS`, for private chats; it touches no webhook), and `commands show` reads that
list back. It is here, with the other calls that need the token, so no further module may call the
Bot API.

Nothing printed or raised here holds the bot token or the secret: a failure says what Telegram
answered (its error code and description) and what to check.
"""

import argparse
from datetime import UTC, datetime
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.telegram import botapi, dispatch, webhook
from apps.telegram.logfilters import redact
from apps.telegram.util import is_number

DEFAULT_MAX_CONNECTIONS = 4
# The commands are the same for everyone who writes privately to the bot; groups get none.
PRIVATE_CHATS = {"type": "all_private_chats"}
GO_BACK = (
    "To give the bot back to Telegram Serverless run `npx tgcloud webhook sync` "
    "(telegram-bot/README.md)."
)


def _connections(value: str) -> int:
    """`--max-connections`: a whole number from 1 to 100 (Telegram's own range)."""
    if len(value) > 3 or not is_number(value) or not 1 <= int(value) <= 100:
        raise argparse.ArgumentTypeError("must be a whole number from 1 to 100")
    return int(value)


def _when(unix: object) -> str:
    """A Unix time as the union writes them (`3 Nov 2020, 08:30am UTC`), or `unknown`."""
    if type(unix) is not int:
        return "unknown"
    try:
        moment = datetime.fromtimestamp(unix, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return "unknown"
    meridiem = "am" if moment.hour < 12 else "pm"
    return f"{moment.day} {moment:%b %Y}, {moment:%I:%M}{meridiem} UTC"


def _clean(text: object, limit: int = 300) -> str:
    """Something Telegram said, safe to print: one line, cut short, no token."""
    return redact(" ".join(str(text or "").split()))[:limit]


class Command(BaseCommand):
    help = (
        "Point the Telegram bot's webhook at this site (set), show where it points (info), or "
        "remove it (delete). Run it with TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET in the "
        "environment, from your own machine or a one-off container, not a Cloud Run job."
    )

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True, metavar="{set,info,delete}")
        set_ = actions.add_parser(
            "set", help="Point Telegram at this site (replaces any other webhook of the bot)."
        )
        set_.add_argument(
            "--max-connections",
            type=_connections,
            default=DEFAULT_MAX_CONNECTIONS,
            metavar="N",
            help="Simultaneous connections Telegram may open, 1 to 100 "
            f"(default {DEFAULT_MAX_CONNECTIONS}).",
        )
        set_.add_argument(
            "--drop-pending",
            action="store_true",
            help="Throw away the updates Telegram has queued for the bot, not deliver them.",
        )
        set_.add_argument(
            "--allow-http",
            action="store_true",
            help="Send the address even though PUBLIC_BASE_URL is not https (Telegram delivers "
            "only to https: this is for a tunnel in development).",
        )
        actions.add_parser("info", help="Show where Telegram sends this bot's updates.")
        commands = actions.add_parser(
            "commands",
            help="Set, or show, the list of commands Telegram offers when someone types '/'.",
        )
        commands.add_argument("how", choices=["set", "show"])
        delete = actions.add_parser(
            "delete", help="Remove the bot's webhook (the bot receives nothing afterwards)."
        )
        delete.add_argument(
            "--drop-pending",
            action="store_true",
            help="Throw away the updates Telegram has queued for the bot.",
        )

    def handle(self, *args, action: str, **options):
        if not botapi.configured():
            raise CommandError(
                "TELEGRAM_BOT_TOKEN is not set. This command talks to Telegram with the bot's "
                "token (from @BotFather), so run it where that is in the environment: your own "
                "machine, or a one-off container."
            )
        getattr(self, f"_{action}")(**options)

    # --- Talking to Telegram ---------------------------------------------------------------------
    def _telegram(self, method: str, params: dict):
        """The result of a Bot API call, or a `CommandError` that says what went wrong."""
        try:
            return botapi.call(method, params)
        except botapi.TelegramRefused as exc:
            hint = ""
            if exc.code in (401, 404):
                hint = " Check that TELEGRAM_BOT_TOKEN is the bot's current token (@BotFather)."
            raise CommandError(
                f"Telegram refused {method} (error {exc.code}): {_clean(exc.description)}.{hint}"
            ) from None
        except botapi.TelegramUnreachable as exc:
            raise CommandError(
                f"Could not get an answer from Telegram for {method} ({_clean(exc)}). "
                "Check the connection and try again."
            ) from None

    def _say(self, line: str = "") -> None:
        self.stdout.write(redact(line))

    # --- commands --------------------------------------------------------------------------------
    def _commands(self, how: str, **_):
        if how == "show":
            listed = self._telegram("getMyCommands", {"scope": PRIVATE_CHATS})
            if not isinstance(listed, list) or not listed:
                return self._say("Telegram offers no commands to private chats.")
            self._say(f"Telegram offers {len(listed)} commands to private chats:")
            for item in listed:
                if isinstance(item, dict):
                    self._say(
                        f"/{_clean(item.get('command'), 40)}  {_clean(item.get('description'))}"
                    )
            return None
        self._telegram(
            "setMyCommands",
            {
                "commands": [
                    {"command": name, "description": text} for name, text in dispatch.BOT_COMMANDS
                ],
                "scope": PRIVATE_CHATS,
            },
        )
        self._say(
            f"Set {len(dispatch.BOT_COMMANDS)} commands for private chats. "
            "Telegram shows them when someone types /."
        )
        return None

    # --- set -------------------------------------------------------------------------------------
    def _set(self, *, max_connections: int, drop_pending: bool, allow_http: bool, **_):
        secret = webhook.current_secret()
        if not secret:
            raise CommandError(
                "TELEGRAM_WEBHOOK_SECRET is not set. Make one (at least 32 of letters, digits, "
                '_ and -: python -c "import secrets; print(secrets.token_urlsafe(48))"), put the '
                "same value in the web service's environment and here, then run this again."
            )
        url = settings.PUBLIC_BASE_URL + webhook.PATH
        if not url.startswith("https://") and not allow_http:
            raise CommandError(
                f"PUBLIC_BASE_URL is {settings.PUBLIC_BASE_URL}, which is not https: Telegram "
                "delivers updates only to https addresses. Set PUBLIC_BASE_URL to the site's real "
                "address, or pass --allow-http to send it anyway (a tunnel, in development)."
            )
        params = {
            "url": url,
            "secret_token": secret,
            "allowed_updates": list(webhook.ALLOWED_UPDATES),
            "max_connections": max_connections,
        }
        if drop_pending:
            params["drop_pending_updates"] = True
        self._telegram("setWebhook", params)
        self._say(f"Webhook set: Telegram will post the bot's updates to {url}")
        self._say(
            f"Update types: {', '.join(webhook.ALLOWED_UPDATES)}. "
            f"Connections: up to {max_connections}."
        )
        if drop_pending:
            self._say("Updates Telegram had queued were thrown away.")
        self._say(
            "The site needs TELEGRAM_ENABLED=true, TELEGRAM_BOT_TOKEN and the same "
            "TELEGRAM_WEBHOOK_SECRET to answer. The Telegram Serverless relay no longer receives "
            "updates (a bot has one webhook)."
        )
        self._say(GO_BACK)
        self._say("Run `telegram_webhook info` to see what Telegram reports.")

    # --- info ------------------------------------------------------------------------------------
    def _info(self, **_):
        info = self._telegram("getWebhookInfo", {})
        if not isinstance(info, dict):
            raise CommandError("Telegram answered getWebhookInfo with something unexpected.")
        url = info.get("url") if isinstance(info.get("url"), str) else ""
        ours = settings.PUBLIC_BASE_URL + webhook.PATH

        if not url:
            self._say("No webhook is set: Telegram has nowhere to send this bot's updates.")
        elif url in (ours, ours + "/"):
            self._say(f"The webhook points at this site's {webhook.PATH}: {url}")
        else:
            # Only the host: another service's address can carry an identifier that is not ours
            # to print, and the host is enough to tell where it points.
            host = urlsplit(url).hostname or "an unreadable address"
            self._say(
                f"The webhook points somewhere else, not at this site's {webhook.PATH}: {host} "
                "(for example Telegram Serverless). `telegram_webhook set` points it here."
            )
        self._say(f"Pending updates: {info.get('pending_update_count', 0)}")
        error = _clean(info.get("last_error_message"))
        if error:
            self._say(f"Last error: {_when(info.get('last_error_date'))}: {error}")
        else:
            self._say("Last error: none")
        allowed = info.get("allowed_updates")
        if isinstance(allowed, list) and allowed:
            self._say(f"Update types: {', '.join(_clean(kind, 40) for kind in allowed)}")
        else:
            self._say("Update types: Telegram's default set (not limited to what the bot handles)")
        if "max_connections" in info:
            self._say(f"Connections: up to {_clean(info['max_connections'], 10)}")

    # --- delete ----------------------------------------------------------------------------------
    def _delete(self, *, drop_pending: bool, **_):
        self._telegram("deleteWebhook", {"drop_pending_updates": True} if drop_pending else {})
        self._say("Webhook removed: Telegram no longer sends this bot's updates anywhere.")
        if drop_pending:
            self._say("Updates Telegram had queued were thrown away.")
        self._say(GO_BACK)
