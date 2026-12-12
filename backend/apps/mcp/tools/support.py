"""What the read tools share: borrowing the REST API's filters, search and serializers, trimming
their output for an assistant, and finding one record by number or reference.

A read tool must show what the REST API shows the same person, so it does not rebuild any of it.
It takes the REST API's scoped queryset (`loan_queryset(actor)` and the like), narrows it with the
REST API's own `FilterSet` and `SearchFilter` (`filtered`, `searched`), and renders it with the REST
API's serializer (`serializer_context`). All that is left to the tool is choosing which fields an
assistant needs (`pick`) and keeping free text short in a list (`clipped`).
"""

import re
from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any

from django.http import Http404
from django.shortcuts import get_object_or_404
from django_filters.utils import translate_validation
from rest_framework.filters import SearchFilter

from apps.core.exceptions import DomainError
from apps.mcp.registry import ToolContext

# Primary keys in the schema are bounded so that a huge number is a tidy refusal, not a database
# error.
MAX_ID = 2**31 - 1

# Free text longer than this is shortened in a list (the single-record tool returns it whole).
LIST_TEXT_LIMIT = 200


# --- Input schemas -----------------------------------------------------------------------------
def object_schema(properties: Mapping[str, Any], required: Iterable[str] = ()) -> dict[str, Any]:
    """An input schema: an object with exactly these properties and nothing else."""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties),
        "additionalProperties": False,
    }
    if required := list(required):
        schema["required"] = required
    return schema


def id_property(description: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": 1, "maximum": MAX_ID, "description": description}


def text_property(description: str, max_length: int = 100) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "maxLength": max_length, "description": description}


def flag_property(description: str) -> dict[str, Any]:
    return {"type": "boolean", "default": False, "description": description}


def lookup_properties(noun: str, example: str) -> dict[str, Any]:
    """`id` and `reference`, of which a tool that finds one record by either takes exactly one."""
    return {
        "id": id_property(f"The {noun}'s number, as shown in the `id` field of a list."),
        "reference": text_property(
            f"The {noun}'s reference, such as {example}. Give this or `id`, not both.", 20
        ),
    }


# --- Borrowing the REST API --------------------------------------------------------------------
def serializer_context(ctx: ToolContext) -> dict[str, Any]:
    """The context REST serializers expect, with the key's actor as `request.user`, so the
    `actions` flags say what *this key* may do (nothing, for a read-only key)."""
    return {"request": SimpleNamespace(user=ctx.actor)}


def filtered(filterset_class: type, queryset, params: Mapping[str, Any]):
    """`queryset` narrowed by the REST API's own `FilterSet`. Parameters that are None are left
    out; one the filter cannot accept (the id of a committee that does not exist) is a validation
    error that the dispatcher reports to the assistant."""
    data = {name: value for name, value in params.items() if value is not None}
    filterset = filterset_class(data, queryset=queryset)
    if not filterset.is_valid():
        raise translate_validation(filterset.errors)
    return filterset.qs


def searched(queryset, viewset: type, text: str | None):
    """`queryset` narrowed by the REST API's `?search=` (`SearchFilter` over the viewset's
    `search_fields`: every word must match somewhere), or unchanged for no text."""
    if not text or not text.strip():
        return queryset
    request = SimpleNamespace(query_params={"search": text})
    return SearchFilter().filter_queryset(request, queryset, viewset)


# --- Trimming ----------------------------------------------------------------------------------
def pick(data: Mapping[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    """Only `fields` of `data`, in that order. A whitelist, so a field added to a serializer later
    is not handed to an assistant until someone decides it should be."""
    return {name: data[name] for name in fields if name in data}


def clip(text: str, limit: int = LIST_TEXT_LIMIT) -> str:
    """`text` cut at `limit` characters, with an ellipsis if anything was left out."""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def clipped(data: dict[str, Any], *fields: str, limit: int = LIST_TEXT_LIMIT) -> dict[str, Any]:
    """`data` with the named text fields shortened (in place; returns it for chaining)."""
    for name in fields:
        if isinstance(data.get(name), str):
            data[name] = clip(data[name], limit)
    return data


# --- Finding one record ------------------------------------------------------------------------
def parse_reference(prefix: str, value: str) -> int | None:
    """The number in a reference such as `LN-00012` (any case, spacing, or leading zeros), or None
    if `value` is not a reference with that prefix."""
    match = re.fullmatch(rf"\s*{re.escape(prefix)}\s*-?\s*0*(\d{{1,12}})\s*", value, re.IGNORECASE)
    return int(match.group(1)) if match else None


def find_record(queryset, arguments: Mapping[str, Any], *, noun: str, prefix: str):
    """The one record of `queryset` named by `arguments["id"]` or `arguments["reference"]`.

    `queryset` is already limited to what the person may see, so a record that exists but belongs to
    someone else's committee is "not found", exactly as it is in the REST API."""
    given = [name for name in ("id", "reference") if arguments.get(name) is not None]
    if len(given) != 1:
        raise DomainError(
            f"Say which {noun} with exactly one of id or reference (a reference looks like "
            f"{prefix}-00001).",
            code="invalid",
        )
    if given[0] == "id":
        pk = int(arguments["id"])
    else:
        pk = parse_reference(prefix, arguments["reference"])
        if pk is None:
            raise DomainError(
                f"{arguments['reference'][:20]!r} is not a {noun} reference. "
                f"They look like {prefix}-00001.",
                code="invalid",
            )
    if pk > MAX_ID:
        raise Http404
    return get_object_or_404(queryset, pk=pk)


def as_int(value: Any) -> int | None:
    """An optional whole-number argument as an `int` (`jsonschema` accepts `3.0` for an integer)."""
    return None if value is None else int(value)
