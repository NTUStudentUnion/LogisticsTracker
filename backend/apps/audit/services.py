from typing import Any


def record(
    actor,
    action: str,
    entity=None,
    summary: str = "",
    changes: dict[str, Any] | None = None,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
):
    """Append an audit entry.

    `entity` is the model instance acted on (its model name and pk are stored); for deleted rows
    pass `entity_type` and `entity_id` explicitly. `actor` may be None for system actions such as
    scheduled reminders.
    """
    from .models import AuditEntry

    if entity is not None:
        entity_type = entity_type or entity._meta.model_name
        entity_id = entity_id if entity_id is not None else entity.pk
    return AuditEntry.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        actor_label=getattr(actor, "email", "") or "system",
        action=action,
        entity_type=entity_type or "",
        entity_id=entity_id,
        summary=summary[:255],
        changes=changes or {},
    )
