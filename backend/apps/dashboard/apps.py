from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.dashboard"
    label = "dashboard"

    def ready(self) -> None:
        from . import digest  # noqa: F401  (registers the weekly digest job)
