"""Checking a tool call's arguments: the schema, and the text the database cannot hold."""

import pytest

from apps.mcp import schemas

SCHEMA = {
    "type": "object",
    "properties": {
        "q": {"type": "string"},
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}


def test_a_valid_instance_has_no_problems():
    validator = schemas.validator_for(SCHEMA)
    assert schemas.problems(validator, {"q": "chairs", "lines": [{"note": "ok"}]}) == []


def test_an_invalid_schema_is_refused_when_the_validator_is_built():
    from jsonschema.exceptions import SchemaError

    with pytest.raises(SchemaError):
        schemas.validator_for({"type": "object", "properties": 5})


@pytest.mark.parametrize(
    ("instance", "where"),
    [
        ({"q": "a\x00b"}, "q"),
        ({"q": "\ud800"}, "q"),
        ({"q": "\udfff trailing"}, "q"),
        ({"lines": [{"note": "fine"}, {"note": "bad\x00"}]}, "lines.1.note"),
        ({"a\x00": 1}, "(an argument name)"),
        ({"lines": [["x", "\x00"]]}, "lines.0.1"),
    ],
)
def test_text_the_database_cannot_hold_is_found_with_its_path(instance, where):
    assert schemas.unstorable_text(instance) == where


@pytest.mark.parametrize(
    "instance",
    [
        {},
        {"q": "Café ✓ 日本語 😀"},  # a surrogate *pair* is one ordinary character in Python
        {"q": "tab\tnewline\n and \x1f control characters are storable"},
        {"lines": [{"note": ""}], "q": None},
        {"n": 5, "flag": True},
    ],
)
def test_ordinary_text_is_not_flagged(instance):
    assert schemas.unstorable_text(instance) is None
