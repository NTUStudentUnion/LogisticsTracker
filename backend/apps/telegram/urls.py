from django.urls import path

from . import views

urlpatterns = [
    path("api/auth/telegram/callback", views.telegram_callback, name="telegram-callback"),
]
