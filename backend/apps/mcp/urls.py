from django.urls import path

from . import oauth_views
from .views import mcp_endpoint

# Both spellings, so a client configured with or without the trailing slash is served directly:
# a redirect would turn a POST into a GET and drop the Authorization header.
urlpatterns = [
    path("api/mcp", mcp_endpoint, name="mcp"),
    path("api/mcp/", mcp_endpoint, name="mcp-slash"),
    # How an assistant signs in (OAuth). The two discovery documents have to be at these well-known
    # paths, outside /api (apps/core/spa.py and deploy/Caddyfile send them here); the rest is under
    # /api like everything else the backend owns.
    path(
        ".well-known/oauth-protected-resource",
        oauth_views.protected_resource,
        name="oauth-protected-resource",
    ),
    path(
        ".well-known/oauth-protected-resource/api/mcp",
        oauth_views.protected_resource,
        name="oauth-protected-resource-mcp",
    ),
    path(
        ".well-known/oauth-authorization-server",
        oauth_views.authorization_server,
        name="oauth-authorization-server",
    ),
    path("api/oauth/register", oauth_views.register, name="oauth-register"),
    path("api/oauth/token", oauth_views.token, name="oauth-token"),
    path("api/oauth/revoke", oauth_views.revoke, name="oauth-revoke"),
]
