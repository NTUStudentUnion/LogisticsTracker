"""What to call a person before they have said: a name guessed from their email address.

An administrator may invite someone by email alone. Until that person signs in and chooses their
own display name, the account shows a name worked out here, so lists and emails never show a blank.
At sign-in the name Microsoft holds for the account replaces the guess (still unconfirmed), and the
person is then asked to keep it or change it (`User.display_name_confirmed`).

NTU's directory writes its names between hash signs ("#LIM JIA JUN#", "#Students' Union-Information
Technology Committee Chairperson#"), and the same signs can start an address, so they are stripped
here along with any other punctuation at either end.
"""

import re
import unicodedata

# The longest display name the `User.display_name` column holds.
MAX_LENGTH = 120

# Between words of an address's local part: "john.tan", "john_tan", "john+loans".
_WORD_BREAK = re.compile(r"[._+\s]+")


def _is_edge(char: str) -> bool:
    """Spaces, "#", punctuation and symbols: what `cleanName` in `frontend/src/lib/avatar.ts`
    strips."""
    return char.isspace() or char == "#" or unicodedata.category(char)[0] in "PS"


def _strip_edges(text: str) -> str:
    start, end = 0, len(text)
    while start < end and _is_edge(text[start]):
        start += 1
    while end > start and _is_edge(text[end - 1]):
        end -= 1
    return text[start:end]


def clean_display_name(name: object) -> str:
    """A name without the "#" (or other punctuation) that wraps it, at most 120 characters.

    The same rule as `cleanName` in `frontend/src/lib/avatar.ts`, which the account avatar uses:
    "#LIM JIA JUN#" becomes "LIM JIA JUN". Anything that is not a string, or holds nothing but
    punctuation, gives "".
    """
    if not isinstance(name, str):
        return ""
    name = _strip_edges(" ".join(unicodedata.normalize("NFC", name).split()))
    return _strip_edges(name[:MAX_LENGTH])


def _capitalise(word: str) -> str:
    """ "john" -> "John", "mary-jane" -> "Mary-Jane"; "JTAN001" and "ab12" are left as they are."""
    return "-".join(
        part.capitalize() if part.isalpha() and part.islower() else part for part in word.split("-")
    )


def name_from_email(email: str) -> str:
    """A readable name guessed from an email address's local part.

    "john.tan@e.ntu.edu.sg" gives "John Tan", "#jtan001@e.ntu.edu.sg" gives "jtan001" (a word with a
    digit is left as typed), and "su-itc@ntu.edu.sg" gives "Su-Itc". An address whose local part is
    nothing but punctuation falls back to the whole address, so the result is never blank.
    """
    email = (email or "").strip()
    local = email.rsplit("@", 1)[0] if "@" in email else email
    words = [_capitalise(_strip_edges(word)) for word in _WORD_BREAK.split(_strip_edges(local))]
    name = clean_display_name(" ".join(word for word in words if word))
    return name or email[:MAX_LENGTH]
