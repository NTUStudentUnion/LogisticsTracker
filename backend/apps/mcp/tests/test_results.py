"""The result helpers: success and failure shapes, the size bound and pagination."""

import pytest

from apps.catalog.models import Committee
from apps.core.exceptions import DomainError
from apps.mcp import results
from apps.mcp.schemas import problems, validator_for


def test_ok_gives_text_and_structured_content_that_agree():
    outcome = results.ok({"a": [1, {"b": None}], "c": "é"})
    assert outcome == {
        "content": [{"type": "text", "text": '{"a":[1,{"b":null}],"c":"é"}'}],
        "structuredContent": {"a": [1, {"b": None}], "c": "é"},
        "isError": False,
    }


def test_fail_is_an_error_result_with_the_message_and_a_code():
    assert results.fail("Nope.", code="no") == {
        "content": [{"type": "text", "text": "Nope."}],
        "structuredContent": {"error": {"code": "no", "detail": "Nope."}},
        "isError": True,
    }


def test_the_size_limit_is_in_bytes_of_utf_8_not_characters(monkeypatch):
    monkeypatch.setattr(results, "MAX_RESULT_BYTES", 100)
    assert results.ok({"t": "x" * 80})["isError"] is False
    # 60 characters of three bytes each: short in characters, over the limit in bytes
    with pytest.raises(results.ResultTooLarge) as caught:
        results.ok({"t": "€" * 60})
    assert isinstance(caught.value, DomainError)
    assert caught.value.code == "result_too_large"
    assert "smaller limit" in caught.value.message


def test_the_real_limit_is_about_sixteen_thousand_tokens():
    assert results.MAX_RESULT_BYTES == 64 * 1024


def test_paging_properties_match_what_paginate_enforces():
    properties = results.paging_properties()
    assert properties["limit"]["maximum"] == results.MAX_LIMIT == 50
    assert properties["limit"]["default"] == results.DEFAULT_LIMIT
    assert properties["page"]["minimum"] == 1
    # a fresh copy each time, so one tool cannot change another's schema
    properties["limit"]["maximum"] = 1
    assert results.paging_properties()["limit"]["maximum"] == 50


def test_a_short_list_can_choose_a_bigger_default_page():
    assert results.paging_properties(50)["limit"]["default"] == 50
    page = results.paginate(list(range(60)), {}, default_limit=50)
    assert page["limit"] == 50 and len(page["items"]) == 50 and page["has_more"] is True
    # what the client asks for still wins, and the ceiling still holds
    assert results.paginate(list(range(60)), {"limit": 10}, default_limit=50)["limit"] == 10
    assert results.paginate(list(range(60)), {}, default_limit=500)["limit"] == 50


def test_the_paging_properties_are_valid_json_schema():
    schema = {
        "type": "object",
        "properties": results.paging_properties(),
        "additionalProperties": False,
    }
    validator = validator_for(schema)
    assert problems(validator, {"page": 2, "limit": 50}) == []
    assert problems(validator, {"limit": 51}) == ["limit: 51 is greater than the maximum of 50"]
    assert problems(validator, {"page": 0}) == ["page: 0 is less than the minimum of 1"]


# --- paginate ----------------------------------------------------------------------------------
ROWS = list(range(1, 8))  # 7 rows


@pytest.mark.parametrize(
    ("arguments", "items", "has_more"),
    [
        ({}, [1, 2, 3, 4, 5, 6, 7], False),
        ({"limit": 3}, [1, 2, 3], True),
        ({"limit": 3, "page": 2}, [4, 5, 6], True),
        ({"limit": 3, "page": 3}, [7], False),
        ({"limit": 3, "page": 4}, [], False),  # past the end
        ({"limit": 7}, ROWS, False),
        ({"limit": 6}, [1, 2, 3, 4, 5, 6], True),
    ],
)
def test_paginate_a_list(arguments, items, has_more):
    page = results.paginate(ROWS, arguments)
    assert page["items"] == items and page["has_more"] is has_more
    assert page["total"] == 7
    assert page["page"] == arguments.get("page", 1)
    assert page["limit"] == arguments.get("limit", results.DEFAULT_LIMIT)


def test_paginate_serialises_each_row():
    page = results.paginate(ROWS, {"limit": 2}, serialize=lambda n: {"n": n * 10})
    assert page["items"] == [{"n": 10}, {"n": 20}]


def test_paginate_clamps_what_it_is_given_so_a_caller_cannot_ask_for_everything():
    page = results.paginate(list(range(200)), {"limit": 1000, "page": -4})
    assert page["limit"] == 50 and page["page"] == 1 and len(page["items"]) == 50
    assert page["has_more"] is True and page["total"] == 200
    assert results.paginate(ROWS, {"limit": 0})["limit"] == 1


def test_paginate_accepts_whole_number_floats():
    page = results.paginate(ROWS, {"limit": 2.0, "page": 2.0})
    assert page["items"] == [3, 4]


@pytest.mark.django_db
def test_paginate_a_queryset_counts_in_the_database_and_slices_it(
    seeded, django_assert_num_queries
):
    total = Committee.objects.count()
    assert total >= 3
    queryset = Committee.objects.order_by("name")
    with django_assert_num_queries(2):  # one count, one page
        page = results.paginate(queryset, {"limit": 2}, serialize=lambda c: c.name)
    assert page["items"] == [c.name for c in queryset[:2]]
    assert page["total"] == total and page["has_more"] is True


@pytest.mark.django_db
def test_an_unordered_queryset_is_refused_because_its_pages_would_repeat_rows(seeded):
    with pytest.raises(ValueError, match="Order the queryset"):
        results.paginate(Committee.objects.order_by(), {})
