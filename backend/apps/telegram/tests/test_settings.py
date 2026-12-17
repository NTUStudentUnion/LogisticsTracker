"""The Telegram settings (`config/settings.py`). Like the MCP ones they are read when the module is
imported, so each case starts a fresh interpreter, and a value that is not a clear answer must stop
start-up rather than silently switch a security control on or off."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]
NAMES = {
    "DEBUG",
    "SECRET_KEY",
    "TELEGRAM_ENABLED",
    "TELEGRAM_BOT_USERNAME",
    "TELEGRAM_GATEWAY_SECRET",
    "TELEGRAM_GATEWAY_SECRET_PREVIOUS",
    "TELEGRAM_WEBHOOK_SECRET",
    "TELEGRAM_WEBHOOK_SECRET_PREVIOUS",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_OIDC_CLIENT_ID",
    "TELEGRAM_OIDC_CLIENT_SECRET",
    "TELEGRAM_RATE_LIMIT_PER_MINUTE",
}
PRINT = (
    "import config.settings as s; "
    "print(s.TELEGRAM_ENABLED, repr(s.TELEGRAM_BOT_USERNAME), s.TELEGRAM_RATE_LIMIT_PER_MINUTE, "
    "bool(s.TELEGRAM_GATEWAY_SECRET), bool(s.TELEGRAM_BOT_TOKEN))"
)


# What the webhook settings came out as: the two secrets, and whether the placeholder text counts.
PRINT_WEBHOOK = (
    "import config.settings as s; "
    "print(repr(s.TELEGRAM_WEBHOOK_SECRET), repr(s.TELEGRAM_WEBHOOK_SECRET_PREVIOUS))"
)


def load(program: str = PRINT, **env: str) -> subprocess.CompletedProcess:
    clean = {k: v for k, v in os.environ.items() if k not in NAMES}
    return subprocess.run(  # noqa: S603  (our own interpreter and a fixed program)
        [sys.executable, "-c", program],
        cwd=BACKEND,
        env={**clean, "DEBUG": "true", "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_it_is_off_until_it_is_set_up():
    result = load()
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "''", "30", "False", "False"]


def test_blank_values_mean_the_defaults():
    result = load(
        TELEGRAM_ENABLED="",
        TELEGRAM_RATE_LIMIT_PER_MINUTE="  ",
        TELEGRAM_BOT_USERNAME="",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_GATEWAY_SECRET="",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "''", "30", "False", "False"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("true", True), ("1", True), ("on", True), (" Yes ", True), ("false", False), ("off", False)],
)
def test_the_switch_reads_the_usual_words(value, expected):
    result = load(TELEGRAM_ENABLED=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == str(expected)


@pytest.mark.parametrize("value", ["maybe", "enabled", "2", "tru"])
def test_an_unclear_switch_stops_start_up(value):
    result = load(TELEGRAM_ENABLED=value)
    assert result.returncode != 0 and "TELEGRAM_ENABLED must be true or false" in result.stderr


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("NtuLogisticsBot", "NtuLogisticsBot"),
        ("@NtuLogisticsBot", "NtuLogisticsBot"),
        ("a_b_cbot", "a_b_cbot"),
        ("abBOT", "abBOT"),  # five characters: the shortest Telegram allows
    ],
)
def test_the_bot_username_is_kept_without_its_at_sign(value, kept):
    result = load(TELEGRAM_BOT_USERNAME=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[1] == repr(kept)


@pytest.mark.parametrize(
    "value", ["NtuLogistics", "bot", "abot", "has space bot", "https://t.me/xbot", "9botbot"]
)
def test_a_bot_username_that_is_not_one_stops_start_up(value):
    result = load(TELEGRAM_BOT_USERNAME=value)
    assert result.returncode != 0 and "TELEGRAM_BOT_USERNAME" in result.stderr


@pytest.mark.parametrize(("value", "expected"), [("0", "0"), ("45", "45")])
def test_the_rate_limit_may_be_set_or_switched_off(value, expected):
    result = load(TELEGRAM_RATE_LIMIT_PER_MINUTE=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[2] == expected


@pytest.mark.parametrize("value", ["-1", "many", "1.5"])
def test_a_bad_rate_limit_stops_start_up(value):
    result = load(TELEGRAM_RATE_LIMIT_PER_MINUTE=value)
    assert result.returncode != 0 and "TELEGRAM_RATE_LIMIT_PER_MINUTE" in result.stderr


@pytest.mark.parametrize(
    "name",
    ["TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS", "TELEGRAM_OIDC_CLIENT_SECRET"],
)
def test_a_short_secret_is_refused(name):
    result = load(**{name: "short"})
    assert result.returncode != 0 and name in result.stderr and "too short" in result.stderr


PLACEHOLDER = "placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add"


@pytest.mark.parametrize(
    "name",
    [
        "TELEGRAM_GATEWAY_SECRET",
        "TELEGRAM_GATEWAY_SECRET_PREVIOUS",
        "TELEGRAM_OIDC_CLIENT_SECRET",
        "TELEGRAM_BOT_TOKEN",
    ],
)
def test_the_deployments_placeholder_is_never_a_credential(name):
    """Terraform fills a secret nobody has set yet with a public placeholder so Cloud Run can start;
    the application must treat it as 'not set', not as a (known) secret or a malformed token."""
    result = load(**{name: PLACEHOLDER})
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[3:] == ["False", "False"]


def test_a_long_enough_secret_is_taken():
    result = load(TELEGRAM_GATEWAY_SECRET="x" * 40)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[3] == "True"


@pytest.mark.parametrize("value", ["not-a-token", "123:short", "abc:" + "A" * 35, ":" + "A" * 35])
def test_a_bot_token_that_is_not_shaped_like_one_stops_start_up(value):
    result = load(TELEGRAM_BOT_TOKEN=value)
    assert result.returncode != 0 and "TELEGRAM_BOT_TOKEN" in result.stderr
    assert value not in result.stderr  # the value itself is never echoed


def test_a_real_looking_bot_token_is_taken():
    result = load(TELEGRAM_BOT_TOKEN="123456789:" + "A" * 35)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[4] == "True"


# --- The webhook secrets (the second way to host the bot) -----------------------------------------
WEBHOOK_NAMES = ["TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_WEBHOOK_SECRET_PREVIOUS"]


def webhook(**env: str) -> subprocess.CompletedProcess:
    return load(PRINT_WEBHOOK, **env)


def test_the_webhook_secrets_are_blank_until_they_are_set():
    result = webhook()
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["''", "''"]


@pytest.mark.parametrize("name", WEBHOOK_NAMES)
def test_a_short_webhook_secret_is_refused(name):
    result = webhook(**{name: "short"})
    assert result.returncode != 0 and name in result.stderr and "too short" in result.stderr


@pytest.mark.parametrize("name", WEBHOOK_NAMES)
@pytest.mark.parametrize(
    "bad",
    [
        "has a space " + "x" * 30,
        "x" * 31 + "!",
        "x" * 31 + "é",
        "x" * 31 + "+",
        "x" * 31 + "/",
        "x" * 31 + ":",
        "x" * 31 + ".",
        "x" * 31 + "=",  # urlsafe base64 padding: Telegram does not take it
        "x" * 257,
    ],
    ids=["space", "bang", "accent", "plus", "slash", "colon", "dot", "equals", "257 characters"],
)
def test_a_webhook_secret_telegram_would_refuse_stops_start_up(name, bad):
    """Telegram takes 1 to 256 of A-Z, a-z, 0-9, _ and - as `secret_token`; anything else would
    only fail on the day `telegram_webhook set` is run."""
    result = webhook(**{name: bad})
    assert result.returncode != 0 and name in result.stderr
    assert "letters, digits, underscores and hyphens" in result.stderr
    assert bad not in result.stderr  # a secret is never echoed


@pytest.mark.parametrize("name", WEBHOOK_NAMES)
@pytest.mark.parametrize(
    "good",
    ["x" * 32, "A1_-" * 8, "x" * 256, "abc-DEF_123-" * 4],
    ids=["32", "all four kinds", "256", "a mix"],
)
def test_a_webhook_secret_of_the_allowed_kind_is_taken(name, good):
    result = webhook(**{name: good})
    assert result.returncode == 0, result.stderr
    index = WEBHOOK_NAMES.index(name)
    assert result.stdout.split()[index] == repr(good)


def test_a_token_urlsafe_secret_is_taken():
    """`secrets.token_urlsafe(48)`, the command the messages recommend, makes a valid one."""
    import secrets

    value = secrets.token_urlsafe(48)
    result = webhook(TELEGRAM_WEBHOOK_SECRET=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == repr(value)


@pytest.mark.parametrize("name", WEBHOOK_NAMES)
def test_the_deployments_placeholder_is_not_a_webhook_secret_either(name):
    result = webhook(**{name: PLACEHOLDER})
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["''", "''"]


def test_a_secret_that_is_only_padded_with_blanks_is_trimmed_not_refused():
    result = webhook(TELEGRAM_WEBHOOK_SECRET="  " + "x" * 40 + "  ")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == repr("x" * 40)


def test_the_gateway_secrets_are_not_held_to_the_webhook_rule():
    """The gateway's secret is a bearer token in a header, not a `secret_token`: its characters
    were never restricted, and tightening them would stop a deployment that works."""
    result = load(TELEGRAM_GATEWAY_SECRET="a secret/with:other+characters=" + "x" * 20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[3] == "True"
