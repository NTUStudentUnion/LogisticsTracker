"""Settings are evaluated at import time, so each case runs in a fresh interpreter."""

import json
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


def read_settings(expression: str, **env) -> subprocess.CompletedProcess:
    """Evaluate `expression` (using `s`, the settings module) in a fresh interpreter, as JSON."""
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in {"DEBUG", "SECRET_KEY", "SPA_DIST_DIR", "DATABASE_URL"}
        and not k.startswith("DB_")
    }
    return subprocess.run(  # noqa: S603 (the expression is written in this file)
        [
            sys.executable,
            "-c",
            f"import json, config.settings as s; print(json.dumps({expression}))",
        ],
        cwd=BACKEND,
        env={**clean, "DEBUG": "true", "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


COMMON = "django.middleware.common.CommonMiddleware"
SPA = "apps.core.spa.SpaMiddleware"


def test_the_spa_is_not_served_unless_asked():
    result = read_settings("[s.SPA_DIST_DIR, s.MIDDLEWARE]")
    assert result.returncode == 0, result.stderr
    directory, middleware = json.loads(result.stdout)
    assert directory == ""
    assert SPA not in middleware


def test_a_blank_spa_dist_dir_means_the_same_as_unset():
    result = read_settings("s.MIDDLEWARE", SPA_DIST_DIR="   ")
    assert result.returncode == 0, result.stderr
    assert SPA not in result.stdout


def test_the_spa_middleware_comes_straight_after_common_middleware():
    result = read_settings("s.MIDDLEWARE", SPA_DIST_DIR="/app/spa")
    assert result.returncode == 0, result.stderr
    middleware = json.loads(result.stdout)
    assert middleware.index(SPA) == middleware.index(COMMON) + 1
    # ...and so before the CSRF check, which a POST to a page must not reach.
    assert middleware.index(SPA) < middleware.index("django.middleware.csrf.CsrfViewMiddleware")
