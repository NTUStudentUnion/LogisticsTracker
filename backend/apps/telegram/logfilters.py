"""A logging filter that keeps the bot's API token out of log lines.

Nothing logs the token on purpose, and `botapi.py` never lets the address (which holds it) out of
the module. This is the net under that: a record that somehow carries `bot123456:AbC...` or a bare
token is rewritten before a handler formats it.
"""

import logging
import re

# `bot<id>:<secret>` as it appears in an API address, and `<id>:<secret>` as BotFather prints it.
_TOKEN = re.compile(r"(?:bot)?[0-9]{3,20}:[A-Za-z0-9_-]{30,}")
REMOVED = "[telegram-token-removed]"


def redact(text: str) -> str:
    return _TOKEN.sub(REMOVED, text)


class RedactBotTokens(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            # A malformed logging call (`logger.warning("%s %s", x)`) anywhere in the process.
            # A handler reports that as "--- Logging error ---", but it runs its filters outside
            # that guard, so raising here would crash the caller. Leave it to the handler.
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = None
        if record.exc_info:
            # A traceback is formatted later from the exception; render it now, scrubbed, so the
            # handler prints that and not the original.
            formatted = logging.Formatter().formatException(record.exc_info)
            record.exc_text = redact(formatted)
        return True
