"""Domain errors and the API exception handler.

Services raise `DomainError` (or Django's `ValidationError`) for business-rule violations. The
handler turns them into a consistent JSON body: `{"detail": "...", "code": "..."}` for domain
errors and DRF's usual field-keyed body for validation errors.

Requests run inside a transaction (ATOMIC_REQUESTS), and the handler marks it for rollback, so a
rejected request never leaves partial writes behind.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler, set_rollback


class DomainError(Exception):
    """A business rule was broken. `message` is safe to show to the user."""

    status_code = status.HTTP_400_BAD_REQUEST

    def __init__(self, message: str, code: str = "invalid", status_code: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        if status_code is not None:
            self.status_code = status_code


class Conflict(DomainError):
    status_code = status.HTTP_409_CONFLICT

    def __init__(self, message: str, code: str = "conflict"):
        super().__init__(message, code)


def api_exception_handler(exc, context):
    if isinstance(exc, DomainError):
        set_rollback()
        return Response({"detail": exc.message, "code": exc.code}, status=exc.status_code)
    if isinstance(exc, DjangoValidationError):
        exc = DRFValidationError(
            detail=exc.message_dict if hasattr(exc, "error_dict") else exc.messages
        )
    return exception_handler(exc, context)
