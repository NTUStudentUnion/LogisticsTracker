"""Root URL configuration.

Layout:
    /healthz            liveness/readiness probe (no auth)
    /api/health         the same check, for Cloud Run (see the comment on the route)
    /api/live           liveness only, no database: Cloud Run's liveness probe
    /api/schema/        OpenAPI schema (drf-spectacular)
    /api/auth/...       session and Microsoft sign-in endpoints
    /api/v1/...         the REST API (see config/api_urls.py)
    /api/mcp            the MCP endpoint for AI assistants (apps/mcp; not in the OpenAPI schema)
    /api/telegram/gateway  the Telegram bot's endpoint (apps/telegram; not in the OpenAPI schema)
    /api/telegram/webhook  the webhook Telegram posts to, the other way to host the bot
    /api/auth/telegram/callback  the return from Telegram login (apps/telegram)
    /django-admin/      Django admin, only when ENABLE_ADMIN is on
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated

from apps.core.views import health, live

schema_permissions = [AllowAny] if settings.DEBUG else [IsAuthenticated]

urlpatterns = [
    path("healthz", health, name="health"),
    # The same view under /api. Cloud Run documents that it reserves "some paths ending with z" and
    # advises avoiding them all, and forum reports have its front end answering /healthz with its
    # own 404 before the request reaches the container. Anything that goes through that front end
    # (the deploy's smoke test, Cloud Run's probes) uses this path; /healthz stays for Docker and
    # Compose.
    path("api/health", health, name="health-api"),
    # Cloud Run's liveness probe: the process answers, the database is not asked (a database
    # outage must not make Cloud Run restart every healthy instance).
    path("api/live", live, name="live"),
    path(
        "api/schema/",
        SpectacularAPIView.as_view(permission_classes=schema_permissions),
        name="schema",
    ),
    path("api/auth/", include("apps.accounts.auth_urls")),
    path("api/v1/", include("config.api_urls")),
    # The MCP endpoint is plain Django, not DRF, so it is not in the OpenAPI schema.
    path("", include("apps.mcp.urls")),
    # The return from Telegram login and the bot's gateway: plain Django, not in the schema.
    path("", include("apps.telegram.urls")),
]

if settings.ENABLE_ADMIN:
    urlpatterns.append(path("django-admin/", admin.site.urls))
