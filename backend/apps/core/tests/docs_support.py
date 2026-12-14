"""Helpers for the tests that compare a hand-written document with the code it describes.

A document is read by its headings and tables, never by line number, and a failure names the
document and the heading so that the person who broke it knows what to edit. See
backend/apps/core/AGENTS.md, "Documents that must equal the code".
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
HAVE_REPOSITORY = (ROOT / "AGENTS.md").exists() and (ROOT / "docs" / "mcp.md").exists()

needs_repository = pytest.mark.skipif(
    not HAVE_REPOSITORY, reason="the whole repository is not mounted here (only backend/)"
)

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def section(relative: str, heading: str) -> str:
    """The text under the heading `heading` (matched exactly, any level) in `relative`, up to the
    next heading of the same or a higher level. Fails, naming the document, if it is not there."""
    lines = read(relative).splitlines()
    start = level = None
    in_fence = False
    for number, line in enumerate(lines):
        if line.startswith("```"):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match and start is None and match.group(2) == heading:
            start, level = number + 1, len(match.group(1))
        elif match and start is not None and len(match.group(1)) <= level:
            return "\n".join(lines[start:number])
    assert start is not None, f"{relative} has no heading {heading!r}: the test finds it by name"
    return "\n".join(lines[start:])


def tables(text: str) -> list[list[list[str]]]:
    """Every pipe table in `text`: a list of tables, each a list of rows (header first), each a
    list of cell strings. The separator row is dropped."""
    found: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        if line.lstrip().startswith("|"):
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
            if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                current.append(cells)
        elif current:
            found.append(current)
            current = []
    return found


def code_spans(cell: str) -> list[str]:
    """The backticked pieces of a cell, in order."""
    return re.findall(r"`([^`]+)`", cell)


def difference(what: str, document: str, heading: str, code: set[str], doc: set[str]) -> str:
    """An assertion message that says exactly what to add to or remove from the document."""
    missing = sorted(code - doc)
    extra = sorted(doc - code)
    lines = [f"{document}, under {heading!r}: the {what} listed there differ from the code."]
    if missing:
        lines.append(f"  in the code but not in the document (add them): {missing}")
    if extra:
        lines.append(f"  in the document but not in the code (remove or rename them): {extra}")
    return "\n".join(lines)
