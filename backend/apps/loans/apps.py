from django.apps import AppConfig


class LoansConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.loans"
    label = "loans"

    def ready(self) -> None:
        from . import jobs  # noqa: F401  (registers the scheduled reminder job)
