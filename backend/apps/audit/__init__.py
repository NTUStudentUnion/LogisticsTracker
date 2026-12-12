"""Audit trail. Call `record(...)` from services, inside the same transaction as the change.

Wrap work done on someone's behalf in `with via("MCP: <key name>"):` and every entry written inside
carries that label, so the log shows an assistant acted (see `apps.audit.services`).
"""

from .services import current_via, record, via

__all__ = ["current_via", "record", "via"]
