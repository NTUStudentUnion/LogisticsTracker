from django.urls import path

from .views import mcp_endpoint

# Both spellings, so a client configured with or without the trailing slash is served directly:
# a redirect would turn a POST into a GET and drop the Authorization header.
urlpatterns = [
    path("api/mcp", mcp_endpoint, name="mcp"),
    path("api/mcp/", mcp_endpoint, name="mcp-slash"),
]
