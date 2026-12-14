"""The documents point at things that exist, and the index of nested guides is complete.

* Root `AGENTS.md`, "Where the detail lives": every file the table names exists, and every
  `AGENTS.md` in the tree has a row (otherwise a session would never be told to read it).
* Every relative Markdown link, and every backticked path that starts `backend/`, `frontend/`,
  `deploy/`, `docs/` or `.github/`, names a file or directory that exists. Paths with a wildcard or
  a placeholder are skipped. `HISTORY` below lists the documents that are records of the past
  (`docs/decisions.md`, `docs/verification.md`): they legitimately name files that were removed, so
  their backticked paths are not checked (their links still are).

They read the repository as text, so they are skipped where only `backend/` is mounted
(backend/apps/core/AGENTS.md).
"""

import os
import re
from pathlib import Path

from apps.core.tests.docs_support import ROOT, code_spans, needs_repository, section, tables

pytestmark = needs_repository

SKIPPED_DIRECTORIES = {
    ".git",
    ".claude",
    ".terraform",
    ".venv",
    "node_modules",
    "dist",
    "staticfiles",
    "__pycache__",
}
SKIPPED_PREFIXES = ("docs/reference",)  # git-ignored, holds the original spreadsheet
HISTORY = {"docs/decisions.md", "docs/verification.md"}
INDEX_HEADING = "Where the detail lives (read this first)"

_FENCE = re.compile(r"```.*?```", re.S)
_LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
_PATH = re.compile(r"`((?:backend|frontend|deploy|docs|\.github)/[^`\s]*)`")


def markdown_files() -> list[str]:
    found = []
    for directory, subdirectories, names in os.walk(ROOT):
        subdirectories[:] = [d for d in subdirectories if d not in SKIPPED_DIRECTORIES]
        for name in names:
            if name.endswith(".md"):
                relative = (Path(directory) / name).relative_to(ROOT).as_posix()
                if not relative.startswith(SKIPPED_PREFIXES):
                    found.append(relative)
    return sorted(found)


def index_rows() -> list[str]:
    found = tables(section("AGENTS.md", INDEX_HEADING))
    assert len(found) == 1, f"AGENTS.md, {INDEX_HEADING!r}: expected one table"
    assert found[0][0][0] == "File", f"AGENTS.md, {INDEX_HEADING!r}: the table's header changed"
    return [code_spans(row[0])[0] for row in found[0][1:]]


def test_the_index_names_files_that_exist():
    named = index_rows()
    assert len(named) >= 8, f"AGENTS.md, {INDEX_HEADING!r}: found only {len(named)} rows"
    missing = [n for n in named if not (ROOT / n).is_file()]
    assert not missing, (
        f"AGENTS.md, {INDEX_HEADING!r}: these rows name files that do not exist: {missing}"
    )


def test_every_nested_agents_file_is_in_the_index():
    in_tree = {f for f in markdown_files() if f.endswith("/AGENTS.md")}
    assert len(in_tree) >= 8, f"only {len(in_tree)} nested AGENTS.md found: is the walk broken?"
    missing = sorted(in_tree - set(index_rows()))
    assert not missing, (
        f"AGENTS.md, {INDEX_HEADING!r}: add a row for {missing} (what it holds, when to read it)"
    )


def test_links_and_named_paths_exist():
    files = markdown_files()
    assert len(files) >= 12
    checked = 0
    missing = []
    for relative in files:
        text = _FENCE.sub("", (ROOT / relative).read_text(encoding="utf-8"))
        directory = (ROOT / relative).parent
        for link in _LINK.findall(text):
            if re.match(r"[a-z][a-z0-9+.-]*:", link):
                continue
            checked += 1
            if not (directory / link).resolve().exists():
                missing.append(f"{relative}: link to {link}")
        if relative in HISTORY:
            continue
        for path in _PATH.findall(text):
            path = path.rstrip(":.,;")
            if any(c in path for c in "*<>{}$"):
                continue
            checked += 1
            if not (ROOT / path).exists():
                missing.append(f"{relative}: `{path}`")
    assert checked >= 100, f"only {checked} links and paths were checked: is the pattern broken?"
    assert not missing, (
        "documents name files that do not exist (fix the document, or if the file was removed "
        "on purpose, the sentence that mentions it):\n  " + "\n  ".join(missing)
    )
