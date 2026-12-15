"""The secrets of linking: one-time codes and the token in the `t.me` link.

Nothing here touches the database. A code is eight digits, which is not much to hide behind a hash:
so what is stored is a *keyed* digest (HMAC-SHA256 with a key derived from the site's `SECRET_KEY`),
and a code is only ever good for ten minutes, once, with five wrong guesses at most (`linking.py`).
The start token is 192 random bits, so it needs no more than a plain digest.
"""

import hmac
import re
import secrets

from django.utils.crypto import salted_hmac

CODE_DIGITS = 8
_CODE = re.compile(rf"\A[0-9]{{{CODE_DIGITS}}}\Z", re.ASCII)


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


def new_start_token() -> str:
    """The payload of `https://t.me/<bot>?start=<token>`: Telegram allows A-Z, a-z, 0-9, `_` and
    `-` and up to 64 characters, which is exactly what `token_urlsafe(24)` makes (32 of them)."""
    return secrets.token_urlsafe(24)


def clean_code(typed: str) -> str | None:
    """The digits of a code as people write it (`1234 5678`, `1234-5678`), or None if it is not
    one."""
    digits = re.sub(r"[\s\-]", "", typed or "")
    return digits if _CODE.match(digits) else None


def show_code(code: str) -> str:
    """How a code is shown, in two groups of four: `1234 5678`."""
    return f"{code[: CODE_DIGITS // 2]} {code[CODE_DIGITS // 2 :]}"


def digest(purpose: str, value: str) -> str:
    """A keyed digest of `value` for one purpose (`code`, `start`)."""
    return salted_hmac(f"apps.telegram.{purpose}", value, algorithm="sha256").hexdigest()


def same(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a, b)
