from django.apps import AppConfig


class McpConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.mcp"
    label = "mcp"

    def ready(self) -> None:
        from . import jobs, tools  # noqa: F401  (importing them registers every tool and the job)
