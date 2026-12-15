"""The name guessed for someone invited by email alone, and the cleaning of Microsoft's names."""

import pytest

from apps.accounts.names import MAX_LENGTH, clean_display_name, name_from_email


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("john.tan@e.ntu.edu.sg", "John Tan"),
        ("#lim_jia_jun@e.ntu.edu.sg", "Lim Jia Jun"),
        ("#jtan001@e.ntu.edu.sg", "jtan001"),
        ("JTAN001@e.ntu.edu.sg", "JTAN001"),
        ("mary-jane.lee@example.com", "Mary-Jane Lee"),
        ("su-itc#@ntu.edu.sg", "Su-Itc"),
        ("ada+loans@example.com", "Ada Loans"),
        ("#.@example.com", "#.@example.com"),
    ],
)
def test_name_from_email(email, expected):
    assert name_from_email(email) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("#LIM JIA JUN#", "LIM JIA JUN"),
        (
            "#Students' Union-Information Technology Committee Chairperson#",
            "Students' Union-Information Technology Committee Chairperson",
        ),
        ("  Ada   Lovelace ", "Ada Lovelace"),
        ("###", ""),
        ("", ""),
        (None, ""),
        (42, ""),
    ],
)
def test_clean_display_name(name, expected):
    assert clean_display_name(name) == expected


def test_a_long_name_is_cut_to_the_column():
    assert len(clean_display_name("#" + "a" * 300 + "#")) == MAX_LENGTH
    assert len(name_from_email("a" * 300 + "@example.com")) == MAX_LENGTH
