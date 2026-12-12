"""Checking a tool call's arguments against the tool's `inputSchema` (JSON Schema 2020-12).

The schema is the contract the assistant was shown, so it is also what is enforced: a call that
breaks it is refused before any handler runs (`protocol.InvalidArguments`), and a handler can rely
on the shape (types, enums, limits, no unknown keys) without re-checking it.
"""

import re
from typing import Any

from jsonschema import Draft202012Validator

MAX_PROBLEMS = 5
_MAX_PROBLEM_LENGTH = 200  # an error can quote the offending value, which may be huge

# Valid JSON, yet not storable: PostgreSQL refuses NUL in text, and an unpaired surrogate
# (`"\ud800"`) is not UTF-8. A tool that put either into a query or a row would fail with a
# database error that is nothing the assistant did wrong, so they are refused with the other bad
# arguments.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def validator_for(schema: dict[str, Any]) -> Draft202012Validator:
    """A validator for `schema`, which must itself be a valid schema (raises SchemaError)."""
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def unstorable_text(instance: Any) -> str | None:
    """The path (`lines.0.note`) of the first string in `instance` that holds a NUL or an unpaired
    surrogate, or None. Keys are checked as well as values. It keeps its own stack rather than
    recursing, so a deeply nested value cannot hit Python's recursion limit."""
    pending: list[tuple[str, Any]] = [("", instance)]
    while pending:
        path, value = pending.pop()
        if isinstance(value, str):
            if _UNSTORABLE.search(value):
                return path or "(the arguments)"
        elif isinstance(value, dict):
            for key, item in value.items():
                if _UNSTORABLE.search(key):
                    return "(an argument name)"
                pending.append((f"{path}.{key}" if path else key, item))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                pending.append((f"{path}.{index}" if path else str(index), item))
    return None


def problems(validator: Draft202012Validator, instance: Any) -> list[str]:
    """What is wrong with `instance`, as short sentences naming the argument; empty if nothing."""
    found = sorted(
        validator.iter_errors(instance), key=lambda error: [str(p) for p in error.absolute_path]
    )
    lines = []
    for error in found[:MAX_PROBLEMS]:
        where = ".".join(str(part) for part in error.absolute_path)
        message = error.message
        if len(message) > _MAX_PROBLEM_LENGTH:
            message = message[: _MAX_PROBLEM_LENGTH - 1] + "…"
        lines.append(f"{where}: {message}" if where else message)
    if len(found) > MAX_PROBLEMS:
        lines.append(f"and {len(found) - MAX_PROBLEMS} more problems")
    return lines
