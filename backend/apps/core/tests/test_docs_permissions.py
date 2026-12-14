"""The permission codes in `backend/AGENTS.md` are the registry's.

`apps/accounts/permissions.py` is the home of the codes. `backend/AGENTS.md`, "Permission codes",
repeats them three ways, and each is compared here:

* the table of every code;
* the sentence naming the codes a read-only key holds (`read_only=True` in the registry);
* the sentence naming the codes no assistant tool needs (the registry of tools is the home).

They read the document as text, so they are skipped where only `backend/` is mounted
(backend/apps/core/AGENTS.md).
"""

import re

from apps.accounts.permissions import PERMISSIONS, READ_ONLY_CODES
from apps.core.tests.docs_support import (
    code_spans,
    difference,
    needs_repository,
    section,
    tables,
)
from apps.mcp import registry

pytestmark = needs_repository

DOCUMENT = "backend/AGENTS.md"
HEADING = "Permission codes"
CODES = {p.code for p in PERMISSIONS}


def codes_in(text: str) -> set[str]:
    return {s for s in code_spans(text) if re.fullmatch(r"[a-z_]+\.[a-z_]+", s)}


def sentence_with(phrase: str) -> str:
    """The sentence of the section that contains `phrase`. A sentence ends at a full stop or colon
    followed by a capital letter, so the dots inside codes do not end one."""
    text = " ".join(section(DOCUMENT, HEADING).split())
    for sentence in re.split(r"(?<=[.:])\s+(?=[A-Z])", text):
        if phrase in sentence:
            return sentence
    raise AssertionError(f"{DOCUMENT}, {HEADING!r}: no sentence contains {phrase!r}")


def test_the_table_lists_exactly_the_registered_codes():
    found = tables(section(DOCUMENT, HEADING))
    assert found, f"{DOCUMENT}, {HEADING!r}: no table"
    listed = {code for row in found[0][1:] for code in codes_in(row[0])}
    assert len(listed) >= 10, f"{DOCUMENT}, {HEADING!r}: found only {len(listed)} codes"
    assert listed == CODES, difference("permission codes", DOCUMENT, HEADING, CODES, listed)


def test_the_read_only_codes_are_the_flagged_ones():
    named = codes_in(sentence_with("read_only=True"))
    assert named == set(READ_ONLY_CODES), difference(
        "read-only codes (sentence naming `read_only=True`)",
        DOCUMENT,
        HEADING,
        set(READ_ONLY_CODES),
        named,
    )


def test_the_codes_no_tool_needs_are_the_unused_ones():
    used = {code for spec in registry.REGISTRY.values() for code in spec.permissions}
    unused = CODES - used
    named = codes_in(sentence_with("No tool needs"))
    assert named == unused, difference(
        "codes that no assistant tool needs (sentence beginning 'No tool needs')",
        DOCUMENT,
        HEADING,
        unused,
        named,
    )
