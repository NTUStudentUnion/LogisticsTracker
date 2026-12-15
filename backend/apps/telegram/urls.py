from django.urls import path

from . import gateway, views

urlpatterns = [
    path("api/auth/telegram/callback", views.telegram_callback, name="telegram-callback"),
    # With and without the trailing slash, both straight to the view: a redirect would turn the POST
    # into a GET and drop its Authorization header (as for /api/mcp).
    path("api/telegram/gateway", gateway.telegram_gateway, name="telegram-gateway"),
    path("api/telegram/gateway/", gateway.telegram_gateway, name="telegram-gateway-slash"),
]
