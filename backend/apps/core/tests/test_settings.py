"""Settings are evaluated at import time, so each case runs in a fresh interpreter."""

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]


def load_settings(**env) -> subprocess.CompletedProcess:
    # Start from a clean slate so the developer's own environment cannot change the outcome.
    clean = {k: v for k, v in os.environ.items() if k not in {"DEBUG", "SECRET_KEY"}}
    return subprocess.run(
        [sys.executable, "-c", "import config.settings"],
        cwd=BACKEND,
        env={**clean, "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_production_refuses_the_development_secret_key():
    result = load_settings(DEBUG="false", SECRET_KEY="insecure-dev-key-change-me")
    assert result.returncode != 0
    assert "development placeholder" in result.stderr


def test_production_requires_a_secret_key():
    result = load_settings(DEBUG="false")
    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


def test_production_accepts_a_real_secret_key():
    assert load_settings(DEBUG="false", SECRET_KEY="a-long-random-value-0123456789").returncode == 0


def test_development_may_use_the_placeholder():
    assert load_settings(DEBUG="true").returncode == 0
