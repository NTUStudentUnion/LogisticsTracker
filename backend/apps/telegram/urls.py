from django.urls import path

from . import gateway, views, webhook

urlpatterns = [
    path("api/auth/telegram/callback", views.telegram_callback, name="telegram-callback"),
    # With and without the trailing slash, both straight to the view: a redirect would turn the POST
    # into a GET and drop its Authorization header (as for /api/mcp).
    path("api/telegram/gateway", gateway.telegram_gateway, name="telegram-gateway"),
    path("api/telegram/gateway/", gateway.telegram_gateway, name="telegram-gateway-slash"),
    # The webhook Telegram itself calls (the second way to host the bot). Likewise both forms, and
    # never a redirect: it would turn the POST into a GET and drop the secret-token header.
    path("api/telegram/webhook", webhook.telegram_webhook, name="telegram-webhook"),
    path("api/telegram/webhook/", webhook.telegram_webhook, name="telegram-webhook-slash"),
]
