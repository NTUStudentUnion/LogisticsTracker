"""The numbers the documents quote are the constants in the code.

Each limit has one home: a constant. A document that repeats it carries a phrase built from that
constant here, so changing the constant fails the test until the sentence is updated. The phrases
are few and short on purpose: a test that parses numbers out of prose breaks whenever the prose is
reworded, and a test that breaks that often gets deleted. When a sentence is reworded, change the
phrase here with it.

They read the documents as text, so they are skipped where only `backend/` is mounted
(backend/apps/core/AGENTS.md).
"""

from pathlib import Path

import pytest
from django.conf import settings

from apps.accounts import oauth, services
from apps.core import limits
from apps.core.tests.docs_support import needs_repository, read
from apps.inventory import images
from apps.mcp import results, views
from apps.mcp.tools import support

pytestmark = needs_repository

WORDS = {8: "eight", 10: "ten"}
MIB = 1024 * 1024
KEY_DAYS = ", ".join(str(d) for d in services.TOKEN_EXPIRY_DAYS[:-1]) + (
    f" or {services.TOKEN_EXPIRY_DAYS[-1]}"
)
CONNECTION_DAYS = oauth.CONNECTION_LIFETIME.days


def word(n: int) -> str:
    return WORDS[n]


# (document, the constant the phrase is built from, the phrase)
PHRASES = [
    ("AGENTS.md", "MAX_IMAGES_PER_ITEM", f"up to {word(images.MAX_IMAGES_PER_ITEM)} per item"),
    ("AGENTS.md", "MAX_IMAGES_PER_ITEM", f"up to **{images.MAX_IMAGES_PER_ITEM}** photos"),
    ("AGENTS.md", "CAPTION_MAX_LENGTH", f"at most {images.CAPTION_MAX_LENGTH} characters"),
    ("AGENTS.md", "MAX_UPLOAD_BYTES", f"up to {images.MAX_UPLOAD_BYTES // MIB} MB each"),
    (
        "AGENTS.md",
        "CONNECTION_LIFETIME, MAX_ACTIVE_CONNECTIONS",
        f"lasts {CONNECTION_DAYS} days and {word(oauth.MAX_ACTIVE_CONNECTIONS)} may be connected",
    ),
    ("AGENTS.md", "TOKEN_EXPIRY_DAYS", f"{KEY_DAYS} days and never longer"),
    ("AGENTS.md", "MAX_ACTIVE_TOKENS", f"{word(services.MAX_ACTIVE_TOKENS)} working keys at most"),
    ("docs/mcp.md", "CONNECTION_LIFETIME", f"A connection lasts **{CONNECTION_DAYS} days**"),
    (
        "docs/mcp.md",
        "MAX_ACTIVE_CONNECTIONS, CONNECTION_LIFETIME",
        f"at most {oauth.MAX_ACTIVE_CONNECTIONS} per person; each lasts {CONNECTION_DAYS} days",
    ),
    (
        "docs/mcp.md",
        "MAX_ACTIVE_TOKENS",
        f"You can have up to {services.MAX_ACTIVE_TOKENS} working keys at a time",
    ),
    (
        "docs/mcp.md",
        "TOKEN_EXPIRY_DAYS, TOKEN_NAME_MAX_LENGTH",
        f"a life of {KEY_DAYS} days; a name of up to {services.TOKEN_NAME_MAX_LENGTH} characters",
    ),
    (
        "docs/mcp.md",
        "MCP_RATE_LIMIT_PER_MINUTE (default)",
        f"by default {settings.MCP_RATE_LIMIT_PER_MINUTE} requests a minute",
    ),
    (
        "docs/mcp.md",
        "views.MAX_BODY_BYTES",
        f"a request body may be up to {views.MAX_BODY_BYTES // MIB} MB",
    ),
    (
        "docs/mcp.md",
        "results.MAX_RESULT_BYTES",
        f"a reply is at most {results.MAX_RESULT_BYTES // 1024} KB",
    ),
    (
        "docs/mcp.md",
        "results.DEFAULT_LIMIT, MAX_LIMIT",
        f"({results.DEFAULT_LIMIT} rows by default, {results.MAX_LIMIT} at most)",
    ),
    ("docs/mcp.md", "support.MAX_QTY", f"Quantities are at most {support.MAX_QTY:,}"),
    ("docs/mcp.md", "limits.MAX_LINES", f"a request at most {limits.MAX_LINES} lines"),
    (
        "backend/apps/mcp/AGENTS.md",
        "results.DEFAULT_LIMIT, MAX_LIMIT",
        f"{results.DEFAULT_LIMIT} a page by default and {results.MAX_LIMIT} at most",
    ),
    (
        "backend/apps/mcp/AGENTS.md",
        "results.MAX_RESULT_BYTES",
        f"({results.MAX_RESULT_BYTES // 1024} KB of compact JSON",
    ),
    (
        "backend/apps/mcp/AGENTS.md",
        "limits.MAX_LINES",
        f"at most {limits.MAX_LINES})",
    ),
    ("backend/AGENTS.md", "limits.MAX_BULK_USERS", f"at most {limits.MAX_BULK_USERS} rows"),
    (
        "backend/apps/core/AGENTS.md",
        "limits.MAX_REQUEST_BODY",
        f"over {limits.MAX_REQUEST_BODY // MIB} MiB",
    ),
    (
        "backend/apps/inventory/AGENTS.md",
        "MAX_IMAGES_PER_ITEM",
        f"MAX_IMAGES_PER_ITEM = {images.MAX_IMAGES_PER_ITEM}",
    ),
]


def squashed(relative: str) -> str:
    return " ".join(read(relative).split())


def test_there_are_enough_phrases_to_mean_something():
    assert len(PHRASES) >= 15


@pytest.mark.parametrize(("document", "constant", "phrase"), PHRASES)
def test_the_document_quotes_the_constant(document, constant, phrase):
    assert phrase in squashed(document), (
        f"{document} no longer contains {phrase!r}, which is built from {constant} in the code. "
        f"Either the constant changed (update the document) or the sentence was reworded "
        f"(update the phrase in {Path(__file__).name})."
    )
