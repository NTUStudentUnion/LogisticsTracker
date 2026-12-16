from django.apps import AppConfig


class TelegramConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.telegram"
    label = "telegram"

    def ready(self) -> None:
        from . import jobs  # noqa: F401  (importing it registers the housekeeping job)
