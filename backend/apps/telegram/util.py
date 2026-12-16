"""Small helpers with no dependencies."""

import re


def is_number(text: str) -> bool:
    """True for a string of ASCII digits only.

    `str.isdigit()` is True for `²`, `①` and Arabic-Indic digits, which `int()` then refuses with a
    `ValueError`: a person could make the gateway answer 500 with one odd character. Everything the
    bot reads as a number from text or button data goes through this instead.
    """
    return text.isascii() and text.isdigit()


_PARTIAL_TAG = re.compile(r"<[^>]*$")
_PARTIAL_ENTITY = re.compile(r"&[#A-Za-z0-9]*$")
_TAG = re.compile(r"<(/?)(b|i|u|s|code|pre)>")


def clip_html(text: str, limit: int) -> str:
    """`text` (Telegram HTML) cut to about `limit` characters without breaking its markup.

    A plain slice can leave `<b>` open or `&am` unfinished, and Telegram then refuses the whole
    message ("can't parse entities"): a reply that never shows, or a notification that fails for
    good. This drops an unfinished tag or entity at the cut, adds an ellipsis and closes whatever
    is still open. The result may run a few characters over `limit` for the closing tags.
    """
    if len(text) <= limit:
        return text
    cut = _PARTIAL_ENTITY.sub("", _PARTIAL_TAG.sub("", text[:limit]))
    open_tags: list[str] = []
    for match in _TAG.finditer(cut):
        if not match.group(1):
            open_tags.append(match.group(2))
        elif open_tags and open_tags[-1] == match.group(2):
            open_tags.pop()
    return cut.rstrip() + "…" + "".join(f"</{tag}>" for tag in reversed(open_tags))
