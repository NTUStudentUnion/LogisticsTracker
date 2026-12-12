"""Checking a tool call's arguments against the tool's `inputSchema` (JSON Schema 2020-12).

The schema is the contract the assistant was shown, so it is also what is enforced: a call that
breaks it is refused as invalid params before any handler runs, and a handler can rely on the shape
(types, enums, limits, no unknown keys) without re-checking it.
"""

from typing import Any

from jsonschema import Draft202012Validator

MAX_PROBLEMS = 5
_MAX_PROBLEM_LENGTH = 200  # an error can quote the offending value, which may be huge


def validator_for(schema: dict[str, Any]) -> Draft202012Validator:
    """A validator for `schema`, which must itself be a valid schema (raises SchemaError)."""
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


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
