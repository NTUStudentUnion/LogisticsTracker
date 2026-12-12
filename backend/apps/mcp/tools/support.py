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
from datetime import date
from types import SimpleNamespace
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db.models import Model
from django.http import Http404
from django.shortcuts import get_object_or_404
from django_filters.utils import translate_validation
from rest_framework.filters import SearchFilter

from apps.accounts.scope import can_act_for_committee
from apps.core.exceptions import DomainError
from apps.mcp.registry import ToolContext

# Primary keys in the schema are bounded so that a huge number is a tidy refusal, not a database
# error.
MAX_ID = 2**31 - 1

# Free text longer than this is shortened in a list (the single-record tool returns it whole).
LIST_TEXT_LIMIT = 200

# The limits of the tools that change things. The REST serializers cap names, phone numbers and
# return remarks (`field_limit` reads those caps from them, so the two cannot drift) but leave
# purposes, remarks and decision notes unbounded; an assistant is held to these instead.
MAX_QTY = 100_000
MAX_LINES = 30  # item lines in one request, and entries in one batch of returns
NOTE_MAX_LENGTH = 1000  # a decision note or a reason
FREE_TEXT_MAX_LENGTH = 2000  # a purpose, or remarks
EMAIL_MAX_LENGTH = 254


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


def free_text_property(description: str, max_length: int = FREE_TEXT_MAX_LENGTH) -> dict[str, Any]:
    """Optional text that may be left empty (a purpose, remarks), unlike `text_property`."""
    return {"type": "string", "maxLength": max_length, "description": description}


def note_property(description: str, *, required: bool = False) -> dict[str, Any]:
    """A decision note or a reason. Required ones cannot be empty."""
    return {
        "type": "string",
        "minLength": 1 if required else 0,
        "maxLength": NOTE_MAX_LENGTH,
        "description": description,
    }


def date_property(description: str) -> dict[str, Any]:
    """A calendar date written like 2026-12-31. `format` tells the client; `pattern` is what is
    enforced (a validator does not check `format`), and `date_arg` rejects 2026-02-31."""
    return {
        "type": "string",
        "format": "date",
        "maxLength": 10,
        "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
        "description": f"{description} Written like 2026-12-31.",
    }


def qty_property(description: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": 1, "maximum": MAX_QTY, "description": description}


def email_property(description: str) -> dict[str, Any]:
    return {"type": "string", "maxLength": EMAIL_MAX_LENGTH, "description": description}


def lines_property(description: str, item_properties: Mapping[str, Any], required: Iterable[str]):
    """A bounded list of objects, each with exactly `item_properties`."""
    return {
        "type": "array",
        "minItems": 1,
        "maxItems": MAX_LINES,
        "items": object_schema(item_properties, required),
        "description": description,
    }


def field_limit(serializer_class: type, name: str) -> int:
    """The `max_length` the REST serializer gives `name`, so a tool never allows more (or less)."""
    limit = serializer_class().fields[name].max_length
    if limit is None:  # a REST field with no cap needs a deliberate one here, not a silent None
        raise ValueError(f"{serializer_class.__name__}.{name} has no max_length")
    return limit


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


# --- Reading the arguments of a tool that changes something ------------------------------------
# The REST API trims every text field and refuses a required one that is blank; the services trust
# that, so a tool does the same before it calls them.
def text_arg(arguments: Mapping[str, Any], name: str, *, required: bool = False) -> str:
    """The argument as trimmed text ("" if absent). A required one may not be blank."""
    value = str(arguments.get(name) or "").strip()
    if required and not value:
        raise DomainError(f"{name} cannot be blank.", code="invalid")
    return value


def date_arg(arguments: Mapping[str, Any], name: str) -> date | None:
    """An optional date argument. The schema has checked its shape; this refuses 2026-02-31."""
    value = arguments.get(name)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise DomainError(
            f"{name}: {value} is not a real date. Write it like 2026-12-31.", code="invalid"
        ) from None


def email_arg(arguments: Mapping[str, Any], name: str = "contact_email") -> str:
    """An optional email address, checked the way the REST API checks it."""
    value = text_arg(arguments, name)
    if value:
        try:
            validate_email(value)
        except DjangoValidationError:
            raise DomainError(f"{name}: {value[:80]!r} is not a valid email address.") from None
    return value


def require_own_or_manager(ctx: ToolContext, committee_id: int, *, manage: str) -> None:
    """The REST API's rule for acting on a committee's behalf: people who hold the `manage`
    permission may act for any committee, everyone else only for one they belong to."""
    if not can_act_for_committee(ctx.actor, committee_id, manage=manage):
        raise DomainError("You can only act for your own committees.", code="forbidden")


def active_record(model: type[Model], pk: int, noun: str, list_tool: str):
    """The active committee or location `pk`, or a refusal that says where to find the ids."""
    record = model.objects.filter(pk=pk, is_active=True).first()
    if record is None:
        raise DomainError(
            f"There is no active {noun} with the id {pk}. Use {list_tool} to see the ids.",
            code="not_found",
        )
    return record


# Said in every tool that changes something, so the model is told at the point of use (and not only
# once, in the server's instructions) to check with the person first.
CONFIRM = "Only call this once the person you are helping has agreed to it."

# Said by the tools whose note, reason or remarks is put into an email. The text goes out as it was
# written, from the union's own address and under the Operations Support Committee's name, to the
# people named on the record, and the contact's address is one the requester typed, so it may be
# outside the union. An assistant that has been steered by text it read could use that as a way out
# for data, so the model is told what the field is, where it goes and what to put in it.
EMAILED = (
    "What you write in the note or reason is emailed to the people named on the record exactly as "
    "written, under the Operations Support Committee's name, and they may be outside the union: "
    "write only what the person you are helping has agreed to send, and never details copied "
    "from other people's loans or contacts."
)
