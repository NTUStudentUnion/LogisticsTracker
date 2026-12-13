"""Personal access tokens: their format, generation and hashing.

Pure functions with no database, so they are easy to test and cannot leak anything by accident.
The raw token (`lt_pat_` followed by 43 URL-safe random characters, 256 bits) exists in exactly two
places: the response that creates it and the client that holds it. We keep only its SHA-256 digest.
A fast unsalted hash is the right tool here: the secret is 256 bits of randomness, so there is
nothing to guess or to look up in a rainbow table, unlike a human-chosen password.
"""

import hashlib
import re
import secrets

TOKEN_PREFIX = "lt_pat_"  # noqa: S105  (a public marker, not a credential)
# The other two secrets of the OAuth sign-in (`oauth.py`): the refresh token an assistant keeps to
# get its next access token, and the one-off code that the person's consent turns into for a moment.
# They have their own markers so a secret scanner, and a person reading a log, can tell them apart.
REFRESH_PREFIX = "lt_rft_"
CODE_PREFIX = "lt_cod_"
RANDOM_BYTES = 32
# base64url without padding turns 32 bytes into 43 characters.
RANDOM_LENGTH = 43
TOKEN_LENGTH = len(TOKEN_PREFIX) + RANDOM_LENGTH
# How many of the random characters are kept in the clear so a person can tell their keys apart.
DISPLAY_PREFIX_LENGTH = 8

_TOKEN_FORMAT = re.compile(rf"\A{re.escape(TOKEN_PREFIX)}[A-Za-z0-9_-]{{{RANDOM_LENGTH}}}\Z")
_RANDOM_PART = re.compile(rf"\A[A-Za-z0-9_-]{{{RANDOM_LENGTH}}}\Z")
_BEARER = re.compile(r"\ABearer +([^ ]+)\Z", re.IGNORECASE)
# A token anywhere in a longer text, however much of it there is (a truncated or extended one too).
_TOKEN_IN_TEXT = re.compile(rf"{re.escape(TOKEN_PREFIX)}[A-Za-z0-9_-]*")
REDACTED = f"{TOKEN_PREFIX}[removed]"


def generate_token() -> str:
    """A new random token. Return it to the person once; never store or log it."""
    return TOKEN_PREFIX + secrets.token_urlsafe(RANDOM_BYTES)


def generate_secret(prefix: str) -> str:
    """A new random secret with the given marker (a refresh token or an authorisation code)."""
    return prefix + secrets.token_urlsafe(RANDOM_BYTES)


def has_secret_format(value: object, prefix: str) -> bool:
    """True for a string shaped like a secret that starts with `prefix`; spares a database
    lookup."""
    return (
        isinstance(value, str)
        and len(value) == len(prefix) + RANDOM_LENGTH
        and value.startswith(prefix)
        and _RANDOM_PART.match(value[len(prefix) :]) is not None
    )


def hash_token(raw: str) -> str:
    """The hex SHA-256 digest that is stored and looked up in place of the token."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def has_token_format(value: object) -> bool:
    """True for a string shaped like one of our tokens. A cheap check that spares the database a
    lookup for anything that cannot possibly be one."""
    return isinstance(value, str) and _TOKEN_FORMAT.match(value) is not None


def redact(text: str) -> str:
    """`text` with every token (or anything starting like one) replaced by `lt_pat_[removed]`.

    For text that is about to be written somewhere people read, such as a request line in a log."""
    return _TOKEN_IN_TEXT.sub(REDACTED, text)


def display_prefix(raw: str) -> str:
    """The non-secret part kept for display: the first few random characters (`AbCd1234`)."""
    return raw[len(TOKEN_PREFIX) : len(TOKEN_PREFIX) + DISPLAY_PREFIX_LENGTH]


def parse_bearer_header(header: str | None) -> str | None:
    """The credential in an `Authorization: Bearer <credential>` header, or None.

    The scheme is case-insensitive (RFC 9110); anything else, or a header with more than one
    credential, is not a bearer token."""
    if not header:
        return None
    match = _BEARER.match(header.strip())
    return match.group(1) if match else None
