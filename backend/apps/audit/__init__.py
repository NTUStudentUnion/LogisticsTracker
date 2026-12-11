"""Audit trail. Call `record(...)` from services, inside the same transaction as the change."""

from .services import record

__all__ = ["record"]
