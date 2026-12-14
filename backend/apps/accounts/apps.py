from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    label = "accounts"

    def ready(self) -> None:
        # Importing them registers the OpenAPI authentication scheme and the OAuth housekeeping job.
        from . import jobs, schema  # noqa: F401
