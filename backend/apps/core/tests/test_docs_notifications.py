"""The email categories, events and scheduled jobs in the notifications guide are the code's.

Homes: `apps/notifications/catalog.py` (the categories, whether each is on by default, the
permission it needs), the `send(...)` calls in the apps (which event goes under which category, read
here with `ast`, so a new event is found without anyone registering it), and the `@job(...)`
registry of `apps/notifications/jobs.py`. `backend/apps/notifications/AGENTS.md`, "Notifications",
repeats them in a table and in prose; each is compared here.

They read source and document as text, so they are skipped where only `backend/` is mounted
(backend/apps/core/AGENTS.md).
"""

import ast
import re
from datetime import timedelta

from apps.core.tests.docs_support import (
    ROOT,
    code_spans,
    difference,
    needs_repository,
    section,
    tables,
)
from apps.notifications.catalog import CATEGORIES
from apps.notifications.jobs import REGISTRY as JOBS

pytestmark = needs_repository

DOCUMENT = "backend/apps/notifications/AGENTS.md"
HEADING = "Notifications"
APPS = ROOT / "backend" / "apps"


def literal_strings(node: ast.expr) -> set[str]:
    """The string literals a `send` argument can be: a constant, or an arm of `a if c else b`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return literal_strings(node.body) | literal_strings(node.orelse)
    raise AssertionError(f"line {node.lineno}: an event is not a string literal: {ast.dump(node)}")


def events_in_code() -> dict[str, set[str | None]]:
    """event -> the categories it is sent under (None for a transactional email)."""
    found: dict[str, set[str | None]] = {}
    for path in sorted(APPS.rglob("*.py")):
        parts = path.relative_to(APPS).parts
        if "tests" in parts or "migrations" in parts or "node_modules" in parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            keywords = {k.arg: k.value for k in node.keywords}
            if name != "send" or "event" not in keywords:
                continue
            where = f"{path.relative_to(ROOT)}:{node.lineno}"
            first = node.args[0]
            assert isinstance(first, ast.Constant), f"{where}: the category is not a literal"
            for event in literal_strings(keywords["event"]):
                found.setdefault(event, set()).add(first.value)
    return found


def doc_table() -> list[list[str]]:
    found = [t for t in tables(section(DOCUMENT, HEADING)) if t[0][0] == "Category"]
    assert len(found) == 1, f"{DOCUMENT}, {HEADING!r}: expected one 'Category' table"
    return found[0][1:]


def test_the_code_has_a_plausible_number_of_events():
    events = events_in_code()
    assert len(events) >= 20, f"only {len(events)} send(..., event=...) calls were found"


def test_the_categories_are_the_catalogue():
    rows = doc_table()
    documented = {code_spans(row[0])[0] for row in rows}
    keys = {c.key for c in CATEGORIES}
    assert len(documented) >= 5, f"{DOCUMENT}, {HEADING!r}: found only {len(documented)} categories"
    assert documented == keys, difference("categories", DOCUMENT, HEADING, keys, documented)


def test_each_category_has_the_documented_default_and_permission():
    by_key = {c.key: c for c in CATEGORIES}
    wrong = []
    for row in doc_table():
        spans = code_spans(row[0])
        category = by_key.get(spans[0])
        if category is None:
            continue
        if (row[1].strip() == "on") != category.default_enabled:
            wrong.append(f"{category.key}: default_enabled={category.default_enabled}")
        if set(spans[1:]) != ({category.required_permission} - {None}):
            wrong.append(f"{category.key}: required_permission={category.required_permission}")
    assert not wrong, f"{DOCUMENT}, {HEADING!r}, table 'Category': " + "; ".join(wrong)


def test_the_events_are_listed_under_the_category_they_are_sent_with():
    in_code = events_in_code()
    expected: dict[str, set[str]] = {}
    for event, categories in in_code.items():
        for category in categories - {None}:
            expected.setdefault(category, set()).add(event)
    wrong = []
    for row in doc_table():
        key = code_spans(row[0])[0]
        listed = set(code_spans(row[2]))
        if key in expected and listed != expected[key]:
            wrong.append(difference(f"events of {key}", DOCUMENT, HEADING, expected[key], listed))
    assert not wrong, "\n".join(wrong)


def test_transactional_emails_are_named():
    transactional = {event for event, cats in events_in_code().items() if cats == {None}}
    assert transactional, "no transactional email found: has the extraction broken?"
    text = section(DOCUMENT, HEADING)
    missing = sorted(e for e in transactional if f"`{e}`" not in text)
    assert not missing, (
        f"{DOCUMENT}, {HEADING!r}: transactional emails (category None) not named: {missing}"
    )


def test_the_scheduled_jobs_are_the_registered_ones():
    assert len(JOBS) >= 7, f"only {len(JOBS)} jobs are registered"
    text = section(DOCUMENT, HEADING)
    named = {s for s in code_spans(text) if re.fullmatch(r"[a-z]+(-[a-z]+)+", s)}
    assert named == set(JOBS), difference(
        "scheduled jobs (backticked, hyphenated names)", DOCUMENT, HEADING, set(JOBS), named
    )


def test_the_housekeeping_jobs_are_daily_as_the_guide_says():
    housekeeping = {n: j for n, j in JOBS.items() if n.startswith("housekeeping-")}
    assert len(housekeeping) >= 4
    assert "daily housekeeping jobs" in " ".join(section(DOCUMENT, HEADING).split())
    wrong = sorted(n for n, j in housekeeping.items() if j.every != timedelta(days=1))
    assert not wrong, f"{DOCUMENT} says the housekeeping jobs run daily; these do not: {wrong}"
