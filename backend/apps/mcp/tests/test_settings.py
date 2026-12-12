"""The two settings the endpoint reads (`config/settings.py`): the kill switch and the rate limit.

Settings are evaluated when the module is imported, so each case starts a fresh interpreter, as
`apps/core/tests/test_media_config.py` does. A value that is not a clear answer must stop start-up:
guessing would silently turn a security control on or off.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]


def load_settings(**env: str) -> subprocess.CompletedProcess:
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in {"DEBUG", "SECRET_KEY", "MCP_ENABLED", "MCP_RATE_LIMIT_PER_MINUTE"}
    }
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import config.settings as s; print(s.MCP_ENABLED, s.MCP_RATE_LIMIT_PER_MINUTE)",
        ],
        cwd=BACKEND,
        env={**clean, "DEBUG": "true", "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_endpoint_is_on_and_limited_to_120_a_minute_by_default():
    result = load_settings()
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["True", "120"]


def test_blank_values_mean_the_defaults():
    """A `.env` line with nothing after the `=` must work, whatever Compose does with it."""
    result = load_settings(MCP_ENABLED="", MCP_RATE_LIMIT_PER_MINUTE="  ")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["True", "120"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("false", False), ("False", False), ("0", False), ("no", False), ("off", False),
     ("true", True), ("TRUE", True), ("1", True), ("yes", True), ("on", True), (" false ", False)],
)  # fmt: skip
def test_the_kill_switch_reads_the_usual_words(value, expected):
    result = load_settings(MCP_ENABLED=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == str(expected)


@pytest.mark.parametrize("value", ["maybe", "2", "disabled", "fasle"])
def test_a_kill_switch_that_is_not_a_clear_answer_stops_start_up(value):
    result = load_settings(MCP_ENABLED=value)
    assert result.returncode != 0
    assert "MCP_ENABLED must be true or false" in result.stderr


def test_the_rate_limit_is_a_whole_number_and_zero_means_unlimited():
    for value in ("0", "1", "600", " 30 "):
        result = load_settings(MCP_RATE_LIMIT_PER_MINUTE=value)
        assert result.returncode == 0, result.stderr
        assert result.stdout.split()[1] == value.strip()


@pytest.mark.parametrize("value", ["-1", "many", "1.5", "1e3"])
def test_a_rate_limit_that_is_not_a_whole_number_stops_start_up(value):
    result = load_settings(MCP_RATE_LIMIT_PER_MINUTE=value)
    assert result.returncode != 0
    assert "MCP_RATE_LIMIT_PER_MINUTE must be a whole number" in result.stderr
