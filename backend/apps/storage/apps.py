from django.apps import AppConfig


class StorageConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.storage"
    label = "storage"

    def ready(self) -> None:
        from . import jobs  # noqa: F401  (registers the removal-reminder job)
