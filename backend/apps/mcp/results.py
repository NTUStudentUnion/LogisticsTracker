"""The shapes a tool hands back: a success, a failure the assistant can act on, and a page of rows.

Every result is bounded, because whatever a tool returns goes into a model's context: lists come a
page at a time (50 rows at most), and a result that is still too large is refused with advice on
narrowing it rather than cut off in the middle of its JSON.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import QuerySet

from apps.core.exceptions import DomainError

# The most compact JSON a single result may be, in bytes of UTF-8 (about 16,000 tokens).
MAX_RESULT_BYTES = 64 * 1024

DEFAULT_LIMIT = 20
MAX_LIMIT = 50
# The furthest page a client may ask for. It is far beyond any real list (5 million rows at the
# biggest page size) and keeps the offset a number the database can hold: PostgreSQL refuses an
# offset over 2**63 with an error that would otherwise surface as an internal error for what is
# only odd, but valid, input (`1e30` is a whole number to JSON Schema).
MAX_PAGE = 100_000


class ResultTooLarge(DomainError):
    """Raised by `ok` for a result over `MAX_RESULT_BYTES`. It is a domain error, so the call is
    rolled back and the assistant is told how to ask for less."""

    def __init__(self, size: int) -> None:
        super().__init__(
            f"The result is too large to return ({size:,} bytes; the limit is "
            f"{MAX_RESULT_BYTES:,}). Ask for fewer rows with a smaller limit, or narrow it with a "
            "filter.",
            code="result_too_large",
        )


def ok(data: Mapping[str, Any]) -> dict[str, Any]:
    """A successful result: the data as compact JSON text, and the same object as
    `structuredContent` (what a client that understands structure should use)."""
    if not isinstance(data, Mapping):
        raise TypeError("A tool must return a JSON object.")
    # Round-tripped once, so dates, decimals and ids become plain JSON and the text and the
    # structure are the same thing by construction.
    structured = json.loads(json.dumps(data, cls=DjangoJSONEncoder))
    text = json.dumps(structured, separators=(",", ":"), ensure_ascii=False)
    size = len(text.encode("utf-8"))
    if size > MAX_RESULT_BYTES:
        raise ResultTooLarge(size)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": False,
    }


def fail(message: str, code: str = "error") -> dict[str, Any]:
    """A result that says the tool could not do what was asked, and why. It is an ordinary result
    with `isError: true` (not a protocol error) so that the assistant reads it and can adjust."""
    return {
        "content": [{"type": "text", "text": message}],
        "structuredContent": {"error": {"code": code, "detail": message}},
        "isError": True,
    }


def paging_properties(default_limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """The `page` and `limit` properties to put in the input schema of a list tool.

    `default_limit` is for a short list that is better returned whole than in pages of 20: pass the
    same value to `paginate`."""
    return {
        "page": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_PAGE,
            "default": 1,
            "description": "Which page of results to return, starting at 1.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_LIMIT,
            "default": default_limit,
            "description": f"How many results per page (at most {MAX_LIMIT}).",
        },
    }


def paginate(
    rows: QuerySet | Sequence[Any],
    arguments: Mapping[str, Any],
    serialize: Callable[[Any], Any] | None = None,
    *,
    default_limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """One page of `rows` as `{items, total, page, limit, has_more}`.

    `arguments` are the tool's validated arguments (`page`, `limit`). A queryset must already be
    ordered, because pages of an unordered query repeat and skip rows. A page past the end is an
    empty page: the database is not asked for it, so no page number can reach it as an error."""
    if isinstance(rows, QuerySet) and not rows.ordered:
        raise ValueError("Order the queryset before paginating it.")
    page = max(1, int(arguments.get("page", 1)))
    limit = max(1, min(int(arguments.get("limit", default_limit)), MAX_LIMIT))
    total = rows.count() if isinstance(rows, QuerySet) else len(rows)
    offset = (page - 1) * limit
    chunk = list(rows[offset : offset + limit]) if offset < total else []
    return {
        "items": [serialize(row) for row in chunk] if serialize else chunk,
        "total": total,
        "page": page,
        "limit": limit,
        "has_more": offset + len(chunk) < total,
    }
