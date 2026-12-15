"""The shape of a Telegram handle, and where it is stored."""

import pytest
from django.core.exceptions import ValidationError

from apps.accounts import contacts
from apps.accounts.models import User


@pytest.mark.parametrize(
    "handle",
    [
        "@example",
        "@Example_Name",
        "@abcde",  # five characters: the shortest Telegram allows
        "@a" + "b" * 31,  # thirty-two: the longest
        "@user_1",
        "@a1b2c3",
    ],
)
def test_real_looking_handles_are_accepted(handle):
    assert contacts.is_valid_telegram_handle(handle)
    contacts.validate_telegram_handle(handle)


@pytest.mark.parametrize(
    "handle",
    [
        "example",  # no @
        "@",
        "@abcd",  # too short
        "@a" + "b" * 32,  # too long
        "@1example",  # starts with a digit
        "@_example",  # starts with an underscore
        "@example_",  # ends with an underscore
        "@exa__mple",  # two underscores in a row
        "@exam ple",
        "@exam-ple",
        "@exam.ple",
        "@@example",
        "@exámple",  # not an ASCII letter
        " @example",
        "@example ",
        "@example\n",
        "https://t.me/example",
    ],
)
def test_other_text_is_refused_with_a_message_that_says_what_to_type(handle):
    assert not contacts.is_valid_telegram_handle(handle)
    with pytest.raises(ValidationError) as caught:
        contacts.validate_telegram_handle(handle)
    assert "@example" in caught.value.messages[0]


def test_blank_means_not_given_and_is_always_allowed():
    contacts.validate_telegram_handle("")


def test_the_column_is_as_long_as_the_longest_handle():
    assert User._meta.get_field("telegram").max_length == contacts.TELEGRAM_MAX_LENGTH == 33
    assert contacts.is_valid_telegram_handle("@" + "a" * 32)
