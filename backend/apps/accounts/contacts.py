"""How people can be reached: the format of a Telegram handle.

A handle is stored the way people write it, with the leading `@` ("@example"), so a list of people
can be pasted straight into Telegram's search. Blank means "not given" and is always allowed; a
value that is given must look like a real username, which Telegram describes as 5 to 32 letters,
digits or underscores, starting with a letter. Telegram's own apps also refuse a name that ends in
an underscore or has two in a row, so those are refused here too.

Keep equal to `frontend/src/lib/telegram.ts`, which gives the same answer before anything is sent.
"""

import re

from django.core.exceptions import ValidationError

# The "@" plus the longest username Telegram allows.
TELEGRAM_MAX_LENGTH = 33

_TELEGRAM_HANDLE = re.compile(r"@[A-Za-z](?!\w*__)[A-Za-z0-9_]{3,30}[A-Za-z0-9]", re.ASCII)

TELEGRAM_HELP = (
    "Enter a Telegram username that starts with @, such as @example: 5 to 32 letters, digits or "
    "underscores, beginning with a letter."
)


def is_valid_telegram_handle(value: str) -> bool:
    return _TELEGRAM_HANDLE.fullmatch(value) is not None


def validate_telegram_handle(value: str) -> None:
    """A model-field validator. Blank passes: it means the person has not given one."""
    if value and not is_valid_telegram_handle(value):
        raise ValidationError(TELEGRAM_HELP, code="invalid_telegram_handle")
