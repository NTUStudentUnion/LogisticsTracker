"""The assistant tools in the documents are the tools in the registry.

`apps/mcp/registry.py` is the home of the list. Two documents repeat it:

* `backend/apps/mcp/AGENTS.md`, "The tools": a table per group, with the permission each tool needs
  (and whether it is `destructive`);
* `docs/mcp.md`, "What the assistant can and cannot do": the people's guide, one table for looking
  things up and one for doing the steps.

Each must name every registered tool, no other, put it with the reads or with the writes as the
registry does, and give the permission and the `destructive` flag the registry gives. They read the
documents as text, so they are skipped where only `backend/` is mounted
(backend/apps/core/AGENTS.md).
"""

from apps.core.tests.docs_support import (
    code_spans,
    difference,
    needs_repository,
    section,
    tables,
)
from apps.mcp import registry

pytestmark = needs_repository

AGENTS = "backend/apps/mcp/AGENTS.md"
AGENTS_HEADING = "The tools"
GUIDE = "docs/mcp.md"
GUIDE_HEADING = "What the assistant can and cannot do"


def tool_names(cell: str) -> list[str]:
    return [s for s in code_spans(cell) if s in registry.REGISTRY or s.replace("_", "").isalpha()]


def agents_rows() -> dict[str, tuple[str, list[str]]]:
    """name -> (header of its table's third column, the row's cells), from AGENTS.md."""
    rows = {}
    for table in tables(section(AGENTS, AGENTS_HEADING)):
        header = table[0]
        assert header[0] == "Tool", f"{AGENTS}, {AGENTS_HEADING!r}: unexpected table {header}"
        for cells in table[1:]:
            for name in tool_names(cells[0]):
                rows[name] = (header[2], cells)
    return rows


def test_the_registry_is_not_empty():
    # A guard against the comparisons below agreeing about nothing.
    assert len(registry.REGISTRY) >= 20


def test_agents_md_lists_exactly_the_registered_tools():
    rows = agents_rows()
    assert len(rows) >= 20, f"{AGENTS}, {AGENTS_HEADING!r}: found only {len(rows)} tools"
    assert set(rows) == set(registry.REGISTRY), difference(
        "tools", AGENTS, AGENTS_HEADING, set(registry.REGISTRY), set(rows)
    )


def test_agents_md_puts_each_tool_with_the_reads_or_the_writes():
    wrong = []
    for name, (third, _) in agents_rows().items():
        spec = registry.REGISTRY.get(name)
        if spec is None:
            continue
        documented_write = {"What it does": True, "What it returns": False}[third]
        if documented_write != spec.write:
            kind = "changes things" if spec.write else "only reads"
            wrong.append(f"{name} ({kind} in the registry) is in a {third!r} table")
    assert not wrong, f"{AGENTS}, {AGENTS_HEADING!r}: " + "; ".join(wrong)


def test_agents_md_gives_each_tools_permission():
    wrong = []
    for name, (_, cells) in agents_rows().items():
        spec = registry.REGISTRY.get(name)
        if spec is None:
            continue
        needs = cells[1]
        documented = set() if "any key" in needs else set(code_spans(needs))
        if documented != set(spec.permissions):
            wrong.append(
                f"{name}: the document says {sorted(documented) or 'any key'}, "
                f"the registry {sorted(spec.permissions) or 'any key'}"
            )
    assert not wrong, f"{AGENTS}, {AGENTS_HEADING!r}, column 'Needs': " + "; ".join(wrong)


def test_agents_md_marks_the_destructive_tools():
    wrong = []
    for name, (third, cells) in agents_rows().items():
        spec = registry.REGISTRY.get(name)
        if spec is None or third != "What it does":
            continue
        text = cells[2].replace("*", "")
        documented = "`destructive`" in text and "not `destructive`" not in text
        if documented != spec.destructive:
            wrong.append(f"{name}: registry destructive={spec.destructive}")
    assert not wrong, f"{AGENTS}, {AGENTS_HEADING!r}: the `destructive` mark differs: " + "; ".join(
        wrong
    )


def guide_rows() -> dict[str, tuple[bool, list[str]]]:
    """name -> (is it in the 'do the steps' table, the row's cells), from docs/mcp.md."""
    found = tables(section(GUIDE, GUIDE_HEADING))
    assert len(found) == 2, f"{GUIDE}, {GUIDE_HEADING!r}: expected 2 tables, found {len(found)}"
    rows = {}
    for table in found:
        is_write = table[0][1] == "What it does"
        for cells in table[1:]:
            for name in tool_names(cells[0]):
                rows[name] = (is_write, cells)
    return rows


def test_the_guide_lists_exactly_the_registered_tools():
    rows = guide_rows()
    assert len(rows) >= 20, f"{GUIDE}, {GUIDE_HEADING!r}: found only {len(rows)} tools"
    assert set(rows) == set(registry.REGISTRY), difference(
        "tools", GUIDE, GUIDE_HEADING, set(registry.REGISTRY), set(rows)
    )


def test_the_guide_puts_each_tool_with_the_reads_or_the_steps():
    wrong = [
        name
        for name, (is_write, _) in guide_rows().items()
        if name in registry.REGISTRY and is_write != registry.REGISTRY[name].write
    ]
    assert not wrong, (
        f"{GUIDE}, {GUIDE_HEADING!r}: in the wrong table (look-ups against steps): {sorted(wrong)}"
    )


def test_the_guide_only_names_permissions_the_tool_accepts():
    wrong = []
    for name, (_, cells) in guide_rows().items():
        spec = registry.REGISTRY.get(name)
        if spec is None:
            continue
        for code in code_spans(cells[-1]):
            if "." in code and code not in spec.permissions:
                wrong.append(f"{name} names {code}, the registry says {sorted(spec.permissions)}")
    assert not wrong, f"{GUIDE}, {GUIDE_HEADING!r}: " + "; ".join(wrong)
