"""Reusable viewset base that writes an audit entry for every create, update and delete."""

from django.db.models import Model, ProtectedError
from rest_framework import viewsets

from apps import audit

from .exceptions import Conflict
from .permissions import RolePermission


def _plain(value):
    if isinstance(value, Model):
        return value.pk
    if hasattr(value, "all"):  # related manager
        return sorted(item.pk for item in value.all())
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def snapshot(instance, fields) -> dict:
    return {name: _plain(getattr(instance, name)) for name in fields if hasattr(instance, name)}


def diff(before: dict, after: dict) -> dict:
    return {k: [before.get(k), v] for k, v in after.items() if before.get(k) != v}


class AuditedModelViewSet(viewsets.ModelViewSet):
    """ModelViewSet + role permissions + audit trail.

    Subclasses set `permission_map`, `audit_entity` (e.g. "committee") and `audit_fields` (the
    model attributes worth recording). Deleting something that is still referenced becomes a 409.
    """

    permission_classes = [RolePermission]
    audit_entity = "record"
    audit_fields: tuple[str, ...] = ()

    def audit_label(self, obj) -> str:
        return str(obj)

    def audit_created(self, obj) -> None:
        """Record that `obj` was created. Anything that creates records outside `perform_create`
        (a bulk import) calls this, so its entries read exactly like one made by hand."""
        audit.record(
            self.request.user,
            f"{self.audit_entity}.created",
            obj,
            f"Created {self.audit_entity} {self.audit_label(obj)}",
            snapshot(obj, self.audit_fields),
        )

    def perform_create(self, serializer):
        self.audit_created(serializer.save())

    def perform_update(self, serializer):
        before = snapshot(serializer.instance, self.audit_fields)
        obj = serializer.save()
        changes = diff(before, snapshot(obj, self.audit_fields))
        if changes:
            audit.record(
                self.request.user,
                f"{self.audit_entity}.updated",
                obj,
                f"Updated {self.audit_entity} {self.audit_label(obj)}",
                changes,
            )

    def perform_destroy(self, instance):
        label, pk = self.audit_label(instance), instance.pk
        try:
            instance.delete()
        except ProtectedError as exc:
            raise Conflict(
                f"This {self.audit_entity} is still in use and cannot be deleted. "
                "Deactivate it instead.",
                code="in_use",
            ) from exc
        audit.record(
            self.request.user,
            f"{self.audit_entity}.deleted",
            summary=f"Deleted {self.audit_entity} {label}",
            entity_type=self.audit_entity,
            entity_id=pk,
        )
