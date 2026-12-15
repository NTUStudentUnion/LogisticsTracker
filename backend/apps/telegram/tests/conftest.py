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
