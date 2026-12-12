from django.conf import settings
from django.db import models
from django.utils import timezone

from .services import VIA_MAX_LENGTH


class AuditEntry(models.Model):
    """Append-only record of who did what. Written by services via `apps.audit.record()`."""

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    actor_label = models.CharField(
        max_length=254, blank=True, help_text="Email at the time, kept if the user is removed."
    )
    action = models.CharField(max_length=60, db_index=True, help_text="e.g. loan.approved")
    entity_type = models.CharField(max_length=40, db_index=True)
    entity_id = models.BigIntegerField(null=True, blank=True)
    summary = models.CharField(max_length=255)
    changes = models.JSONField(default=dict, blank=True)
    via = models.CharField(
        max_length=VIA_MAX_LENGTH,
        blank=True,
        default="",
        help_text="How the actor did it when not directly, e.g. 'MCP: Laptop assistant'.",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "audit entries"
        indexes = [models.Index(fields=["entity_type", "entity_id"])]

    def __str__(self) -> str:
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.summary}"
