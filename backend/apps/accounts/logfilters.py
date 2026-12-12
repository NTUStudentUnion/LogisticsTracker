"""A logging filter that keeps access keys out of log lines.

The endpoint ignores a key sent anywhere but the `Authorization` header (`/api/mcp?token=...` is a
`401`), but a client that does it by mistake has already put the key in the request line, and web
servers write that line to their access log. This filter rewrites such a line before a handler
formats it, so the key does not stay on disk. It is a safety net for that mistake; nothing in this
project logs a key on purpose.
"""

import logging

from . import tokens


class RedactAccessKeys(logging.Filter):
    """Replaces every access key in a record's message with `lt_pat_[removed]`."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Cheap first: almost every record has no key, and formatting one costs something.
        if tokens.TOKEN_PREFIX not in str(record.msg) and not any(
            tokens.TOKEN_PREFIX in str(arg) for arg in _args(record)
        ):
            return True
        record.msg = tokens.redact(record.getMessage())
        record.args = None
        return True


def _args(record: logging.LogRecord) -> tuple:
    args = record.args
    if isinstance(args, dict):
        return tuple(args.values())
    return args or ()
