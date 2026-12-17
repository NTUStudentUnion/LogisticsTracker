import itertools
import json

import pytest
import responses

from apps.accounts.models import TokenScope
from apps.telegram import codes
from apps.telegram.models import LinkChallenge, LinkMethod, TelegramAccount

GATEWAY_SECRET = "gateway-secret-" + "x" * 40
WEBHOOK_SECRET = "webhook-secret-" + "w" * 40  # letters, digits and hyphens: what Telegram takes
BOT_TOKEN = "123456789:" + "A" * 35


@pytest.fixture(autouse=True)
def telegram_on(settings):
    """The bot switched on and fully configured, as a deployment has it."""
    settings.TELEGRAM_ENABLED = True
    settings.TELEGRAM_BOT_USERNAME = "TestLogisticsBot"
    settings.TELEGRAM_GATEWAY_SECRET = GATEWAY_SECRET
    settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS = ""
    settings.TELEGRAM_WEBHOOK_SECRET = WEBHOOK_SECRET
    settings.TELEGRAM_WEBHOOK_SECRET_PREVIOUS = ""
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


# --- The webhook: Telegram posts to the site, and the site answers through the Bot API --------
WEBHOOK = "/api/telegram/webhook"
SECRET_HEADER = "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"  # X-Telegram-Bot-Api-Secret-Token
BOT_API = f"https://api.telegram.org/bot{BOT_TOKEN}/"
BOT_METHODS = ("sendMessage", "editMessageText", "answerCallbackQuery")


def message_update(update_id, text, uid=111, username="wendy_m") -> dict:
    """What Telegram sends when a person writes to the bot (as much of it as the bot reads, with the
    extra fields a real update carries)."""
    return {
        "update_id": update_id,
        "message": {
            "message_id": 5,
            "date": 1,
            "text": text,
            "entities": [],
            "from": {"id": uid, "is_bot": False, "first_name": "Someone", "username": username},
            "chat": {"id": uid, "type": "private", "first_name": "Someone", "username": username},
        },
    }


def press_update(update_id, data, uid=111, username="wendy_m", message_id=7) -> dict:
    """What Telegram sends when a person presses a button."""
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb{update_id}",
            "chat_instance": "123",
            "data": data,
            "from": {"id": uid, "is_bot": False, "first_name": "Someone", "username": username},
            "message": {
                "message_id": message_id,
                "date": 1,
                "chat": {"id": uid, "type": "private", "first_name": "Someone"},
                "from": {"id": 123456789, "is_bot": True, "first_name": "Logistics"},
                "text": "the message the button is on",
            },
        },
    }


class Webhook(Gateway):
    """Posts updates to the webhook as Telegram does: the secret in its own header, and an answer
    of `{}` whatever happened (the person is answered through the Bot API, not in the response)."""

    def post(self, body, *, secret=WEBHOOK_SECRET, **extra):
        headers = {SECRET_HEADER: secret} if secret is not None else {}
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.client.post(
            WEBHOOK, data=data, content_type="application/json", **headers, **extra
        )

    def message(self, text, uid=111, username="wendy_m", **extra):
        return self.post(message_update(next(self._ids), text, uid, username), **extra)

    def press(self, data, uid=111, username="wendy_m", message_id=7):
        return self.post(press_update(next(self._ids), data, uid, username, message_id))


@pytest.fixture
def webhook(client):
    return Webhook(client, start=5000)


class BotApi:
    """The Bot API, stubbed: every call the site makes is recorded, and by default each is answered
    `ok`. Nothing here reaches Telegram."""

    def __init__(self, rsps) -> None:
        self.rsps = rsps
        for method in BOT_METHODS:
            self.answer(method, json={"ok": True, "result": True})

    def answer(self, method, **stub) -> None:
        self.rsps.upsert(responses.POST, BOT_API + method, **stub)

    def call_back(self, method, callback) -> None:
        """Answer `method` by running `callback(request)`, which returns (status, headers, body)."""
        self.rsps.remove(responses.POST, BOT_API + method)
        self.rsps.add_callback(
            responses.POST, BOT_API + method, callback=callback, content_type="application/json"
        )

    def refuse(self, method, code, description="Forbidden", **parameters) -> None:
        body = {"ok": False, "error_code": code, "description": description}
        if parameters:
            body["parameters"] = parameters
        self.answer(method, status=code, json=body)

    @property
    def calls(self) -> list[tuple[str, dict]]:
        """Every Bot API call made so far: (method, the JSON it carried), in order."""
        return [
            (call.request.url.rsplit("/", 1)[1], json.loads(call.request.body))
            for call in self.rsps.calls
        ]

    @property
    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]

    @property
    def texts(self) -> list[str]:
        return [params["text"] for _, params in self.calls if "text" in params]


@pytest.fixture
def bot_api():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        yield BotApi(rsps)
