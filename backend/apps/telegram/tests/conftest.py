import itertools
import json

import pytest

from apps.accounts.models import TokenScope
from apps.telegram import codes
from apps.telegram.models import LinkChallenge, LinkMethod, TelegramAccount

GATEWAY_SECRET = "gateway-secret-" + "x" * 40
BOT_TOKEN = "123456789:" + "A" * 35


@pytest.fixture(autouse=True)
def telegram_on(settings):
    """The bot switched on and fully configured, as a deployment has it."""
    settings.TELEGRAM_ENABLED = True
    settings.TELEGRAM_BOT_USERNAME = "TestLogisticsBot"
    settings.TELEGRAM_GATEWAY_SECRET = GATEWAY_SECRET
    settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS = ""
    settings.TELEGRAM_BOT_TOKEN = BOT_TOKEN
    settings.TELEGRAM_OIDC_CLIENT_ID = "987654321"
    settings.TELEGRAM_OIDC_CLIENT_SECRET = "oidc-secret-" + "y" * 20
    settings.TELEGRAM_RATE_LIMIT_PER_MINUTE = 30
    settings.PUBLIC_BASE_URL = "https://logistics.example.org"


@pytest.fixture
def link(make_user):
    """Link a user to a Telegram account directly: `link(user, 111, "wendy_m")`."""

    def _link(user, telegram_id, username="", access=TokenScope.READ):
        return TelegramAccount.objects.create(
            user=user,
            telegram_id=telegram_id,
            username=username,
            access=access,
            method=LinkMethod.OTP_SITE,
        )

    return _link


@pytest.fixture
def challenge_digest():
    return codes.digest


@pytest.fixture
def live_challenges():
    return LinkChallenge.objects.filter(consumed_at__isnull=True)


# The helpers the MCP tests use to build equipment, loans and storage entries through the services.
from apps.mcp.tests.conftest import make_entry, make_item, make_loan, nobody  # noqa: E402,F401

GATEWAY = "/api/telegram/gateway"


class Gateway:
    """Posts updates to the gateway as the Serverless bot would, and reads what comes back."""

    def __init__(self, client, start: int = 1000) -> None:
        self.client = client
        self._ids = itertools.count(start)

    def post(self, body, *, secret=GATEWAY_SECRET, **extra):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {secret}"} if secret is not None else {}
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.client.post(
            GATEWAY, data=data, content_type="application/json", **headers, **extra
        )

    def message(self, text, uid=111, username="wendy_m", **extra):
        update = {
            "update_id": next(self._ids),
            "message": {
                "message_id": 5,
                "date": 1,
                "text": text,
                "from": {"id": uid, "username": username},
                "chat": {"id": uid, "type": "private"},
            },
        }
        return self.post(update, **extra)

    def press(self, data, uid=111, username="wendy_m", message_id=7):
        update = {
            "update_id": next(self._ids),
            "callback_query": {
                "id": f"cb{next(self._ids)}",
                "data": data,
                "from": {"id": uid, "username": username},
                "message": {"message_id": message_id, "chat": {"id": uid, "type": "private"}},
            },
        }
        return self.post(update)

    def say(self, text, **kw) -> list[dict]:
        """What the bot does in answer to a message (the list of actions)."""
        response = self.message(text, **kw)
        assert response.status_code == 200, response.content
        return response.json()["actions"]

    def tap(self, data, **kw) -> list[dict]:
        response = self.press(data, **kw)
        assert response.status_code == 200, response.content
        return response.json()["actions"]


def texts(actions) -> list[str]:
    """The text of every message the actions send or edit."""
    return [
        a["params"]["text"] for a in actions if "text" in a["params"] and "chat_id" in a["params"]
    ]


def callbacks(actions) -> list[str]:
    """Every callback_data on every button in the actions."""
    found = []
    for a in actions:
        markup = a["params"].get("reply_markup") or {}
        for row in markup.get("inline_keyboard", []):
            found += [b["callback_data"] for b in row if "callback_data" in b]
    return found


def labels(actions) -> list[str]:
    found = []
    for a in actions:
        markup = a["params"].get("reply_markup") or {}
        for row in markup.get("inline_keyboard", []):
            found += [b["text"] for b in row]
    return found


@pytest.fixture
def gateway(client):
    return Gateway(client)
