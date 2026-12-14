"""The REST API and the assistant tools bound free text and lists by the same numbers."""

import pytest

from apps.core import limits
from apps.loans import api as loans_api
from apps.mcp.tools import support
from apps.storage import api as storage_api


def test_the_tools_use_the_same_numbers():
    assert support.NOTE_MAX_LENGTH == limits.NOTE_MAX_LENGTH
    assert support.FREE_TEXT_MAX_LENGTH == limits.FREE_TEXT_MAX_LENGTH
    assert support.MAX_LINES == limits.MAX_LINES


FREE = [
    (loans_api.LoanCreateSerializer, "purpose"),
    (loans_api.LoanCreateSerializer, "remarks"),
    (loans_api.LoanUpdateSerializer, "purpose"),
    (loans_api.LoanUpdateSerializer, "remarks"),
    (storage_api.StorageCreateSerializer, "remarks"),
    (storage_api.StorageUpdateSerializer, "remarks"),
]
NOTES = [
    (loans_api.ApproveSerializer, "note"),
    (loans_api.ReasonSerializer, "note"),
    (storage_api.NoteSerializer, "note"),
]


@pytest.mark.parametrize(("serializer", "field"), FREE)
def test_free_text_is_bounded(serializer, field):
    assert serializer().fields[field].max_length == limits.FREE_TEXT_MAX_LENGTH


@pytest.mark.parametrize(("serializer", "field"), NOTES)
def test_notes_are_bounded(serializer, field):
    assert serializer().fields[field].max_length == limits.NOTE_MAX_LENGTH


@pytest.mark.parametrize(
    ("serializer", "field"),
    [
        (loans_api.LoanCreateSerializer, "lines"),
        (loans_api.LoanUpdateSerializer, "lines"),
        (loans_api.ApproveSerializer, "lines"),
        (loans_api.ReturnSerializer, "returns"),
    ],
)
def test_lists_are_bounded(serializer, field):
    assert serializer().fields[field].max_length == limits.MAX_LINES


@pytest.mark.django_db
def test_an_overlong_purpose_is_a_validation_error():
    data = {
        "committee": 1,
        "contact_name": "A",
        "needed_from": "2026-01-01",
        "due_date": "2026-01-02",
        "purpose": "x" * (limits.FREE_TEXT_MAX_LENGTH + 1),
        "lines": [],
    }
    s = loans_api.LoanCreateSerializer(data=data)
    assert not s.is_valid()
    assert "purpose" in s.errors
