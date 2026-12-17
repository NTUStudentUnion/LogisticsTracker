"""Django settings for LogisticsTracker.

All deployment-specific values come from environment variables (see `.env.example` at the
repository root). Nothing secret has a usable default outside DEBUG.
"""

import os
import re
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

from config.database import POSTGRES_ENGINE, conn_max_age, database_config, pool_options
from config.media import media_storage

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CSRF_TRUSTED_ORIGINS=(list, []),
    ENABLE_ADMIN=(bool, False),
    DEV_LOGIN_ENABLED=(bool, False),
    SECURE_COOKIES=(bool, False),
    EMAIL_TRANSPORT=(str, "console"),
    SMTP_PORT=(int, 587),
    SMTP_USE_TLS=(bool, True),
    EMAIL_FROM_NAME=(str, "NTUSU Logistics Tracker"),
    WORKER_POLL_SECONDS=(int, 15),
)

DEBUG = env("DEBUG")

SECRET_KEY = env("SECRET_KEY", default="insecure-dev-key-change-me" if DEBUG else None)
# `.env.example` ships the development placeholder; make sure it never reaches a real deployment.
if not DEBUG and SECRET_KEY.startswith("insecure"):
    raise ImproperlyConfigured(
        "SECRET_KEY is still the development placeholder. Set a long random value in .env: "
        'python -c "import secrets; print(secrets.token_urlsafe(64))"'
    )

# Loopback is always allowed so the container health check works whatever ALLOWED_HOSTS says.
ALLOWED_HOSTS = sorted({*env("ALLOWED_HOSTS"), "localhost", "127.0.0.1"})
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

# Public origin of the site as users see it, with no trailing slash. It is used to build the
# Microsoft redirect URI and links inside emails, so it must be right behind a reverse proxy.
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", default="http://localhost:5173").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "apps.core",
    "apps.catalog",
    "apps.accounts",
    "apps.audit",
    "apps.inventory",
    "apps.notifications",
    "apps.loans",
    "apps.storage",
    "apps.dashboard",
    "apps.mcp",
    "apps.telegram",
]

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.RoleBackend"]

MIDDLEWARE = [
    # Outermost, so that it runs last on the way out: when a response is a stream it hands the
    # request's database connection back to the pool before the body is sent, and it answers a
    # request that could not get a connection with 503 (apps/core/dbpool.py). Inert without a pool.
    "apps.core.middleware.DatabasePoolMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Answers /healthz, /api/health and /api/live whatever Host a probe sends
    # (apps/core/middleware.py).
    "apps.core.middleware.HealthCheckMiddleware",
    # 413 for a declared body over 1 MiB, before anything reads it (apps/core/middleware.py).
    "apps.core.middleware.RequestBodyLimitMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# --- The single-page app, served by Django (Cloud Run) -----------------------------------------
# The directory `yarn build` writes (the Cloud Run image sets it). Empty, the default, means Django
# serves no SPA: the dev stack (Vite) and the tests are unchanged. See
# apps/core/spa.py for what it serves and what it leaves to the backend.
SPA_DIST_DIR = env("SPA_DIST_DIR", default="").strip()
if SPA_DIST_DIR:
    # After CommonMiddleware (so the Host is checked first), before CSRF (so a POST to a page is a
    # 405, not a CSRF failure).
    MIDDLEWARE.insert(
        MIDDLEWARE.index("django.middleware.common.CommonMiddleware") + 1,
        "apps.core.spa.SpaMiddleware",
    )

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Either DATABASE_URL (Compose, dev) or the DB_* variables (Cloud SQL through Cloud Run's unix
# socket): see config/database.py. Never both.
DATABASES = {"default": database_config(os.environ)}
# Connections are reused between requests for DB_CONN_MAX_AGE seconds (default 60), and checked
# before reuse, so one that went stale while an instance had no CPU (Cloud Run) or after a database
# restart is replaced instead of failing a request. With gunicorn's threads each thread holds its
# own connection, so an API instance holds at most workers x threads (deploy/gcp/gunicorn.conf.py).
DATABASES["default"]["CONN_MAX_AGE"] = conn_max_age(os.environ)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
# Optionally (DB_POOL_MAX_SIZE, off by default) one pool of connections per gunicorn worker process,
# shared by its threads, instead of a connection per thread: see config/database.py. With a pool
# CONN_MAX_AGE is 0 (conn_max_age said so) and CONN_HEALTH_CHECKS makes the pool check a connection
# when it is borrowed.
_pool = pool_options(os.environ)
if _pool is not None:
    if DATABASES["default"]["ENGINE"] != POSTGRES_ENGINE:
        raise ImproperlyConfigured("DB_POOL_MAX_SIZE needs PostgreSQL: the pool is psycopg's.")
    DATABASES["default"].setdefault("OPTIONS", {})["pool"] = _pool
# Every request is one transaction: audit rows and queued emails commit (or roll back) together
# with the change they describe.
DATABASES["default"]["ATOMIC_REQUESTS"] = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

# British English, Singapore time (NTU). Storage is always UTC.
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Asia/Singapore"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --- Media (equipment photos) -----------------------------------------------------------------
# filesystem (default): files live under MEDIA_ROOT, a Docker volume in the dev stack.
# gcs: a private Google Cloud Storage bucket; credentials come from Application Default
# Credentials (the Cloud Run service account). See config/media.py. There is deliberately no
# MEDIA_URL and no /media/ route: photos are only served by the authenticated API.
# A blank value (an empty line in .env) means the default, as for the other optional settings.
MEDIA_BACKEND = env("MEDIA_BACKEND", default="").strip().lower() or "filesystem"
MEDIA_ROOT = env("MEDIA_ROOT", default="") or str(BASE_DIR / "media")
GS_BUCKET_NAME = env("GS_BUCKET_NAME", default="").strip()

STORAGES = {
    "default": media_storage(MEDIA_BACKEND, GS_BUCKET_NAME),
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
if DEBUG:
    STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}

# --- Sessions, cookies and transport security -------------------------------------------------
# The SPA is served from the same origin as the API (a reverse proxy in production, the Vite dev
# proxy in development), so cookies stay first-party and no CORS configuration is needed.
SESSION_COOKIE_NAME = "logistics_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 12  # 12 hours
CSRF_COOKIE_SAMESITE = "Lax"
# The SPA reads this cookie and echoes it in the X-CSRFToken header.
CSRF_COOKIE_HTTPONLY = False
SECURE_COOKIES = env("SECURE_COOKIES")
SESSION_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_SECURE = SECURE_COOKIES
if SECURE_COOKIES:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# `get_host()` is the `Host` header as sent. Every proxy in front of Django (Vite in development,
# Cloud Run's front end) passes it through unchanged, so nothing needs
# USE_X_FORWARDED_HOST, and with it on a client could pick which allowed host Django reports
# by sending X-Forwarded-Host. It is left off on purpose (apps/core/tests/test_forwarded_host.py).

# --- Django REST Framework --------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.accounts.authentication.SessionAuthentication401"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
    "DATETIME_FORMAT": "iso-8601",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "NTUSU LogisticsTracker API",
    "DESCRIPTION": "Internal logistics tracker for the NTU Students' Union.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "apps.accounts.schema.always_in_responses",
    ],
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    # Name the enums that several serializers and filters share, so they are one component each.
    "ENUM_NAME_OVERRIDES": {
        "LoanStatusEnum": "apps.loans.models.LoanStatus",
        "EmailStatusEnum": "apps.notifications.models.EmailMessage.Status",
        "StorageStatusEnum": "apps.storage.models.StorageStatus",
        "TokenScopeEnum": "apps.accounts.models.TokenScope",
        "TokenStatusEnum": "apps.accounts.models.TokenStatus",
    },
}

# --- Features ---------------------------------------------------------------------------------
ENABLE_ADMIN = env("ENABLE_ADMIN")
# Lets a developer sign in without Microsoft. Refused outright when DEBUG is off.
DEV_LOGIN_ENABLED = env("DEV_LOGIN_ENABLED") and DEBUG
# Email of the first administrator. `seed_defaults` creates (invites) it so that the very first
# Microsoft sign-in is possible on an empty database.
INITIAL_ADMIN_EMAIL = env("INITIAL_ADMIN_EMAIL", default="")

# --- MCP endpoint (apps/mcp) -------------------------------------------------------------------
# Both read leniently from the environment: unset or blank means the default, and anything that is
# not a clear answer stops start-up rather than silently switching a security control on or off.
_TRUE_WORDS = {"1", "true", "yes", "on"}
_FALSE_WORDS = {"0", "false", "no", "off"}


def _mcp_enabled() -> bool:
    raw = env.str("MCP_ENABLED", default="").strip().lower()
    if not raw:
        return True
    if raw in _TRUE_WORDS | _FALSE_WORDS:
        return raw in _TRUE_WORDS
    raise ImproperlyConfigured(f"MCP_ENABLED must be true or false, not {raw!r}.")


def _mcp_rate_limit() -> int:
    raw = env.str("MCP_RATE_LIMIT_PER_MINUTE", default="").strip()
    if not raw:
        return 120
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        raise ImproperlyConfigured(
            f"MCP_RATE_LIMIT_PER_MINUTE must be a whole number of 0 or more, not {raw!r}."
        )
    return value


# The kill switch: when false, /api/mcp answers 404 as if it did not exist (keys stay valid).
MCP_ENABLED = _mcp_enabled()
# Requests per person per minute, all of a person's access keys together (a batch counts one per
# message); 0 turns the limit off. It is counted in the database (apps/mcp/ratelimit.py), so
# every worker and instance shares one count.
MCP_RATE_LIMIT_PER_MINUTE = _mcp_rate_limit()


def _worker_trigger_job() -> str:
    raw = env.str("WORKER_TRIGGER_JOB", default="").strip()
    if raw and not re.fullmatch(r"projects/[^/\s]+/locations/[^/\s]+/jobs/[^/\s]+", raw):
        raise ImproperlyConfigured(
            "WORKER_TRIGGER_JOB must be blank or the full name of a Cloud Run job, "
            f"projects/PROJECT/locations/REGION/jobs/NAME, not {raw!r}."
        )
    return raw


# Cloud Run only. The worker job to start when mail is queued, so it goes out in seconds instead of
# waiting for the scheduled pass (apps/notifications/trigger.py). Blank: never call out.
WORKER_TRIGGER_JOB = _worker_trigger_job()

# --- Telegram bot (apps/telegram) -------------------------------------------------------------
# The bot's code runs on Telegram Serverless (`telegram-bot/`) and forwards what people send it to
# the gateway (`POST /api/telegram/gateway`); this side holds every rule. Read leniently from the
# environment, like the MCP settings: blank means the default, and anything that is not a clear
# answer stops start-up rather than silently switching a security control on or off. The web
# service, the worker and the migrate job share these settings but not the secrets: the gateway
# secret, the webhook secrets and the OIDC client secret are the web service's, the bot token is the
# worker's (and the web service's too, but only when the webhook is used), so a secret that is not
# set where it is not needed is normal.
_TELEGRAM_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,28}[Bb][Oo][Tt]$")
_TELEGRAM_BOT_TOKEN = re.compile(r"^[0-9]{3,20}:[A-Za-z0-9_-]{20,}$")


def _telegram_enabled() -> bool:
    raw = env.str("TELEGRAM_ENABLED", default="").strip().lower()
    if not raw:
        return False
    if raw in _TRUE_WORDS | _FALSE_WORDS:
        return raw in _TRUE_WORDS
    raise ImproperlyConfigured(f"TELEGRAM_ENABLED must be true or false, not {raw!r}.")


def _telegram_rate_limit() -> int:
    raw = env.str("TELEGRAM_RATE_LIMIT_PER_MINUTE", default="").strip()
    if not raw:
        return 30
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        raise ImproperlyConfigured(
            f"TELEGRAM_RATE_LIMIT_PER_MINUTE must be a whole number of 0 or more, not {raw!r}."
        )
    return value


# Terraform puts this text in a secret that only the operator can fill in, so that a Cloud Run
# revision that references it can start (the same placeholder as the SMTP and Microsoft ones). It is
# public, so it must never act as a credential: a secret that still holds it is simply not set.
_SECRET_PLACEHOLDER = "placeholder-not-a-secret"


# What Telegram accepts as the `secret_token` of `setWebhook`: 1 to 256 of these characters. The
# webhook secrets are held to it here, so that a value Telegram would refuse stops start-up instead
# of making `telegram_webhook set` fail on the day it is used.
_WEBHOOK_SECRET_CHARACTERS = re.compile(r"[A-Za-z0-9_-]{1,256}")


def _telegram_secret(name: str, minimum: int, *, webhook: bool = False) -> str:
    value = env.str(name, default="").strip()
    if value.startswith(_SECRET_PLACEHOLDER):
        return ""
    if value and len(value) < minimum:
        raise ImproperlyConfigured(
            f"{name} is too short: use at least {minimum} random characters "
            '(python -c "import secrets; print(secrets.token_urlsafe(48))").'
        )
    if webhook and value and not _WEBHOOK_SECRET_CHARACTERS.fullmatch(value):
        # The value is never echoed: it is a secret.
        raise ImproperlyConfigured(
            f"{name} may hold only letters, digits, underscores and hyphens, and at most 256 "
            "characters: that is all Telegram accepts as a webhook's secret token "
            '(python -c "import secrets; print(secrets.token_urlsafe(48))" makes one).'
        )
    return value


# The kill switch, and off until it is set up: the gateway and the linking API answer as if they
# were not there, and no Telegram message is queued or sent. Linked accounts stay linked.
TELEGRAM_ENABLED = _telegram_enabled()
# The bot's username (ends in "bot"), without the @: it builds the t.me deep link the site shows.
TELEGRAM_BOT_USERNAME = env.str("TELEGRAM_BOT_USERNAME", default="").strip().lstrip("@")
if TELEGRAM_BOT_USERNAME and not _TELEGRAM_USERNAME.match(TELEGRAM_BOT_USERNAME):
    raise ImproperlyConfigured(
        "TELEGRAM_BOT_USERNAME must be the bot's username without the @: 5 to 32 letters, digits "
        f"or underscores, ending in 'bot', not {TELEGRAM_BOT_USERNAME!r}."
    )
# The shared secret the Serverless bot sends with every update (web service). The previous one is
# also accepted, so it can be rotated without a gap: put the new one in the bot, then retire the
# old one.
TELEGRAM_GATEWAY_SECRET = _telegram_secret("TELEGRAM_GATEWAY_SECRET", 32)
TELEGRAM_GATEWAY_SECRET_PREVIOUS = _telegram_secret("TELEGRAM_GATEWAY_SECRET_PREVIOUS", 32)
# The second way to host the bot: Telegram posts updates straight to the site
# (`POST /api/telegram/webhook`), and the site answers through the Bot API. Telegram sends this
# secret in the X-Telegram-Bot-Api-Secret-Token header of every post (it is the `secret_token` that
# `manage.py telegram_webhook set` gave it), and the site compares it in constant time. Web service
# only, and only when the webhook is used: blank leaves the endpoint answering 503 (fails closed).
# The previous one is also accepted, so it can be rotated: see apps/telegram/AGENTS.md.
TELEGRAM_WEBHOOK_SECRET = _telegram_secret("TELEGRAM_WEBHOOK_SECRET", 32, webhook=True)
TELEGRAM_WEBHOOK_SECRET_PREVIOUS = _telegram_secret(
    "TELEGRAM_WEBHOOK_SECRET_PREVIOUS", 32, webhook=True
)
# The bot's API token from BotFather. The worker sends the notifications with it; with the webhook
# the web service sends the replies with it too, so it is also the web service's then. Never logged.
TELEGRAM_BOT_TOKEN = env.str("TELEGRAM_BOT_TOKEN", default="").strip()
if TELEGRAM_BOT_TOKEN.startswith(_SECRET_PLACEHOLDER):
    TELEGRAM_BOT_TOKEN = ""
if TELEGRAM_BOT_TOKEN and not _TELEGRAM_BOT_TOKEN.match(TELEGRAM_BOT_TOKEN):
    raise ImproperlyConfigured("TELEGRAM_BOT_TOKEN is not shaped like a bot token (12345:AbC...).")
# "Log in with Telegram" (OpenID Connect): the Client ID and secret BotFather shows under Login
# Widget. Blank leaves that way of linking off; the OTP ways stay.
TELEGRAM_OIDC_CLIENT_ID = env.str("TELEGRAM_OIDC_CLIENT_ID", default="").strip()
TELEGRAM_OIDC_CLIENT_SECRET = _telegram_secret("TELEGRAM_OIDC_CLIENT_SECRET", 16)
# Updates one Telegram account may send the gateway a minute; 0 turns the limit off.
TELEGRAM_RATE_LIMIT_PER_MINUTE = _telegram_rate_limit()

# --- Microsoft Entra ID (OAuth 2.0 authorization code flow) -----------------------------------
MS_TENANT_ID = env("MS_TENANT_ID", default="").strip()
# Sign-in trusts the email-shaped claims of a token only because the tenant that issued it is the
# union's own (apps/accounts/microsoft.py keeps the same set; a test holds them equal). Under one of
# these aliases anyone with an Entra tenant of their own could present an account whose `mail` is a
# pending invitee's address, so production does not start with one. Blank is fine: Microsoft
# sign-in is then simply off (the Cloud Run image is smoke-tested with no Microsoft settings).
_MS_MULTI_TENANT_ALIASES = frozenset({"common", "organizations", "consumers"})
if not DEBUG and MS_TENANT_ID.lower() in _MS_MULTI_TENANT_ALIASES:
    raise ImproperlyConfigured(
        f"MS_TENANT_ID={MS_TENANT_ID!r} lets accounts from any Microsoft directory sign in. "
        "Set it to your own directory (tenant) ID, or leave it blank to switch Microsoft "
        "sign-in off."
    )
# Other directories whose accounts may sign in too, by directory (tenant) ID: a comma-separated
# list, blank for none. Only IDs (a GUID each), never an alias or a domain name, and only next to a
# home MS_TENANT_ID that is an ID as well: with a list, sign-in goes through Microsoft's
# `organizations` endpoint and the token's `tid` must be the home tenant or one listed
# (apps/accounts/microsoft.py). A mistake here stops start-up in development too, because there is
# no safe way to read it.
_MS_TENANT_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MS_EXTRA_TENANT_IDS = tuple(
    value.strip().lower()
    for value in env("MS_EXTRA_TENANT_IDS", default="").split(",")
    if value.strip()
)
if MS_EXTRA_TENANT_IDS:
    _bad_tenants = [value for value in MS_EXTRA_TENANT_IDS if not _MS_TENANT_GUID.match(value)]
    if _bad_tenants:
        raise ImproperlyConfigured(
            f"MS_EXTRA_TENANT_IDS holds {', '.join(map(repr, _bad_tenants))}: list directory "
            "(tenant) IDs only, such as 00000000-0000-0000-0000-000000000000, separated by commas."
        )
    if not _MS_TENANT_GUID.match(MS_TENANT_ID.lower()):
        raise ImproperlyConfigured(
            "MS_EXTRA_TENANT_IDS needs MS_TENANT_ID to be your own directory (tenant) ID, such as "
            f"00000000-0000-0000-0000-000000000000, not {MS_TENANT_ID!r}."
        )
MS_CLIENT_ID = env("MS_CLIENT_ID", default="")
# The app registration's credential is a certificate, never a client secret (a secret expires within
# two years; a certificate lasts as long as it says). One PEM text holding the private key
# (unencrypted) and its certificate; the certificate alone is uploaded to the app registration. An
# unusable value (blank, the deployment's placeholder, a key that does not match the certificate)
# leaves Microsoft sign-in off: apps/accounts/microsoft.py reads it.
MS_CLIENT_CERTIFICATE = env("MS_CLIENT_CERTIFICATE", default="")

# --- Email -------------------------------------------------------------------------------------
# console: print to the log | smtp: any SMTP server (Mailpit in development, Amazon SES on Google
# Cloud). Microsoft Graph `sendMail` was a third value until 15 Dec 2026 and was removed. In
# production a value that is not one of these stops start-up rather than falling back to anything:
# a leftover `EMAIL_TRANSPORT=graph` would otherwise start fine and fail every message at send
# time. (A test holds this list equal to the transports in apps/notifications/transports.py.)
EMAIL_TRANSPORTS = ("console", "smtp")
EMAIL_TRANSPORT = env("EMAIL_TRANSPORT").strip()
if not DEBUG and EMAIL_TRANSPORT not in EMAIL_TRANSPORTS:
    raise ImproperlyConfigured(
        f"EMAIL_TRANSPORT={EMAIL_TRANSPORT!r} is not a transport. Use one of: "
        f"{', '.join(EMAIL_TRANSPORTS)}. (The Microsoft Graph transport, 'graph', was removed on "
        "15 Dec 2026: set EMAIL_TRANSPORT=smtp with SMTP_HOST, SMTP_USER and SMTP_PASSWORD.)"
    )
EMAIL_FROM_NAME = env("EMAIL_FROM_NAME")
# Address mail is sent from (the SMTP envelope sender).
EMAIL_FROM_ADDRESS = env("EMAIL_FROM_ADDRESS", default="noreply@localhost")
SMTP_HOST = env("SMTP_HOST", default="mailpit")
SMTP_PORT = env("SMTP_PORT")
SMTP_USER = env("SMTP_USER", default="")
SMTP_PASSWORD = env("SMTP_PASSWORD", default="")
SMTP_USE_TLS = env("SMTP_USE_TLS")


def _email_links() -> bool:
    raw = env.str("EMAIL_LINKS", default="").strip().lower()
    if not raw:
        return True
    if raw in _TRUE_WORDS | _FALSE_WORDS:
        return raw in _TRUE_WORDS
    raise ImproperlyConfigured(f"EMAIL_LINKS must be true or false, not {raw!r}.")


# Whether emails link to the site. False writes its address out as text, which neither a mail filter
# nor a mail program takes for a link: the stopgap while the site's address is too new to be trusted
# and Microsoft 365 files mail that links to it as junk (deploy/gcp/README.md, "Sending email"). Set
# it back to true once links no longer do that. (The banner is embedded either way.)
EMAIL_LINKS = _email_links()
WORKER_POLL_SECONDS = env("WORKER_POLL_SECONDS")

# Django 6.1 "mailers": the SMTP connection used by the `smtp` transport (apps/notifications). The
# 20-second `timeout` is smtplib's socket timeout: it applies to each blocking step (connecting,
# then each command), not to the whole message, so a server that stalls at one step costs 20
# seconds there.
# During tests Django swaps this for an in-memory mailbox automatically (`mail.outbox`).
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": SMTP_HOST,
            "port": SMTP_PORT,
            "username": SMTP_USER or None,
            "password": SMTP_PASSWORD or None,
            "use_tls": SMTP_USE_TLS,
            "timeout": 20,
        },
    }
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # Removes an access key that a client put in a URL by mistake from the dev server's request line
    # (production's request line is set in the Dockerfile, which leaves the query string out).
    "filters": {
        "redact_keys": {"()": "apps.accounts.logfilters.RedactAccessKeys"},
        # The Telegram bot token is in the address of every Bot API call: a net under
        # apps/telegram/botapi.py, which never lets the address out of the module.
        "redact_telegram": {"()": "apps.telegram.logfilters.RedactBotTokens"},
    },
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
        # Django's own format for `runserver`'s request lines, restated because naming the logger
        # below replaces its default handler.
        "django.server": {
            "()": "django.utils.log.ServerFormatter",
            "format": "[{server_time}] {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "filters": ["redact_telegram"],
        },
        "django.server": {
            "class": "logging.StreamHandler",
            "formatter": "django.server",
            "filters": ["redact_keys", "redact_telegram"],
        },
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.request": {"level": "WARNING"},
        # The pool's INFO lines ("connection requested", "connection given") would be two log lines
        # for every request; its warnings (a failed reconnect, a discarded connection) stay.
        "psycopg.pool": {"level": "WARNING"},
        "django.server": {"handlers": ["django.server"], "level": "INFO", "propagate": False},
        "apps": {"level": "DEBUG" if DEBUG else "INFO"},
    },
}
