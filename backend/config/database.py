"""Where the database is, chosen by environment.

Kept apart from `settings.py` so it can be tested without importing settings. There are two ways to
say where PostgreSQL is, and exactly one may be used:

    DATABASE_URL      `postgres://user:password@host:5432/name`. What both Compose files and the
                      dev stack use. The default when nothing is set.
    DB_* variables    `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` (and optionally `DB_PORT`).
                      What Cloud Run uses with Cloud SQL, where `DB_HOST` is the directory of the
                      unix socket that Cloud Run mounts: `/cloudsql/PROJECT:REGION:INSTANCE`.

Why separate variables rather than a URL for Cloud SQL: Cloud Run reads the password from Secret
Manager into its own environment variable, and cannot splice a secret into another variable's text,
so a URL would have to be built (and its password percent-encoded) outside Cloud Run, then live in a
plain value that a log line or an error report could print. Separate variables keep the password
where it is a secret and out of anything shaped like a URL. libpq reads a host that starts with `/`
as the directory of a unix socket, and adds the file name (`.s.PGSQL.5432`) itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import environ
from django.core.exceptions import ImproperlyConfigured

POSTGRES_ENGINE = "django.db.backends.postgresql"
DEFAULT_URL = "postgres://tracker:tracker@db:5432/tracker"

# Seconds libpq may take to connect (the whole attempt, including the handshake), for the DB_*
# form. Without it a database that is down leaves a request waiting until Cloud Run's own timeout.
CONNECT_TIMEOUT = 10

# Seconds a connection is kept for reuse between requests (Django's CONN_MAX_AGE). Cloud Run only
# gives an instance CPU while it serves a request, so a long-lived idle connection is wasted at
# best and stale at worst; `CONN_HEALTH_CHECKS` (always on, see settings.py) replaces a dead one
# before it is used.
DEFAULT_CONN_MAX_AGE = 60


def database_config(env: Mapping[str, str], default_url: str = DEFAULT_URL) -> dict[str, Any]:
    """The `DATABASES["default"]` entry for this environment. Blank counts as not set, as for the
    other optional settings. Setting both forms, or half of the DB_* form, stops start-up."""
    url = env.get("DATABASE_URL", "").strip()
    host = env.get("DB_HOST", "").strip()
    other = [name for name in ("DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD") if env.get(name)]

    if url and (host or other):
        raise ImproperlyConfigured(
            "Set DATABASE_URL or the DB_* variables (DB_HOST, DB_NAME, DB_USER, DB_PASSWORD), "
            "not both: it would be a guess which one wins."
        )
    if not host:
        if other:
            raise ImproperlyConfigured(f"{', '.join(other)} set without DB_HOST.")
        return environ.Env.db_url_config(url or default_url)

    missing = [name for name in ("DB_NAME", "DB_USER") if not env.get(name, "").strip()]
    if missing:
        raise ImproperlyConfigured(f"DB_HOST is set, so {' and '.join(missing)} must be too.")
    if ".s.PGSQL." in host:
        raise ImproperlyConfigured(
            "DB_HOST must be the socket's directory (for Cloud SQL, /cloudsql/PROJECT:REGION:"
            "INSTANCE), not the socket file inside it: the driver adds the file name."
        )
    return {
        "ENGINE": POSTGRES_ENGINE,
        "NAME": env["DB_NAME"].strip(),
        "USER": env["DB_USER"].strip(),
        # Not stripped: a password may legitimately start or end with a space.
        "PASSWORD": env.get("DB_PASSWORD", ""),
        "HOST": host,
        "PORT": _port(env.get("DB_PORT", "")),
        "OPTIONS": {"connect_timeout": CONNECT_TIMEOUT},
    }


def _port(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) < 65536:
        raise ImproperlyConfigured(f"DB_PORT must be a port number from 1 to 65535, not {raw!r}.")
    return raw


def conn_max_age(env: Mapping[str, str]) -> int:
    """`DB_CONN_MAX_AGE`: whole seconds, 0 or more; blank means the default."""
    raw = env.get("DB_CONN_MAX_AGE", "").strip()
    if not raw:
        return DEFAULT_CONN_MAX_AGE
    if not raw.isascii() or not raw.isdigit():
        raise ImproperlyConfigured(
            f"DB_CONN_MAX_AGE must be a whole number of seconds, 0 or more, not {raw!r}."
        )
    return int(raw)
