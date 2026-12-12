"""Root URL configuration.

Layout:
    /healthz            liveness/readiness probe (no auth)
    /api/schema/        OpenAPI schema (drf-spectacular)
    /api/auth/...       session and Microsoft sign-in endpoints
    /api/v1/...         the REST API (see config/api_urls.py)
    /api/mcp            the MCP endpoint for AI assistants (apps/mcp; not in the OpenAPI schema)
    /django-admin/      Django admin, only when ENABLE_ADMIN is on
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated

from apps.core.views import health

schema_permissions = [AllowAny] if settings.DEBUG else [IsAuthenticated]

urlpatterns = [
    path("healthz", health, name="health"),
    path(
        "api/schema/",
        SpectacularAPIView.as_view(permission_classes=schema_permissions),
        name="schema",
    ),
    path("api/auth/", include("apps.accounts.auth_urls")),
    path("api/v1/", include("config.api_urls")),
    # The MCP endpoint is plain Django, not DRF, so it is not in the OpenAPI schema.
    path("", include("apps.mcp.urls")),
]

if settings.ENABLE_ADMIN:
    urlpatterns.append(path("django-admin/", admin.site.urls))
