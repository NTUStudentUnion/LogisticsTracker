from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

# Maximum length of AuditEntry.via (kept in step with the model field).
VIA_MAX_LENGTH = 80

# Who is acting *for* the actor right now, for example "MCP: Laptop assistant". Context variables
# are per thread and per task, so one request can never tag another request's entries.
_via: ContextVar[str] = ContextVar("audit_via", default="")


@contextmanager
def via(label: str) -> Iterator[None]:
    """Tag every audit entry written inside the block with how it was done.

        with audit.via("MCP: Laptop assistant"):
            loans.approve(loan, user)  # its audit entry carries via="MCP: Laptop assistant"

    The services never need to know about it: `record` reads the tag itself. Blocks nest (the
    innermost label wins) and the previous label is restored on the way out, even after an error.
    """
    marker = _via.set(label.strip()[:VIA_MAX_LENGTH])
    try:
        yield
    finally:
        _via.reset(marker)


def current_via() -> str:
    """The label set by the innermost active `via(...)` block, or an empty string."""
    return _via.get()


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
    scheduled reminders. The entry's `via` is the label of the enclosing `via(...)` block, if any.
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
        via=current_via(),
    )
