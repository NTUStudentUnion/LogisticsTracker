"""Email content as structured data, rendered into one branded HTML layout and a plain-text twin.

Events describe *what to say* (heading, paragraphs, a few label/value rows, one button); the
layout lives in templates/notifications/email.{html,txt}. That keeps every email consistent with
the NTUSU brand and means no per-event template files.
"""

from dataclasses import dataclass, field
from datetime import date
from functools import cache
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string

from apps.core.models import SiteSettings


@dataclass
class EmailContent:
    subject: str
    heading: str
    paragraphs: list[str] = field(default_factory=list)
    details: list[tuple[str, str]] = field(default_factory=list)
    action_label: str = ""
    action_url: str = ""
    # Extra lines under the button, e.g. "Rejected because ..." blocks.
    notes: list[str] = field(default_factory=list)


def link(path: str) -> str:
    """Absolute URL of a SPA page."""
    return f"{settings.PUBLIC_BASE_URL}{path}"


# The banner at the top of every email travels inside the email (a multipart/related part that the
# HTML names as cid:...), never as an address: a mail filter judges an image loaded from the site as
# it judges a link to it, and mail programs show an embedded image without asking first.
BANNER_CID = "logistics-tracker-banner"
BANNER_PATH = Path(__file__).with_name("assets") / "email-banner.png"


@cache
def banner_png() -> bytes:
    return BANNER_PATH.read_bytes()


ZERO_WIDTH_SPACE = "​"


def written_address(url: str) -> str:
    """A URL as text that reads as the address but is not a link (for `EMAIL_LINKS` off).

    The scheme is dropped and an invisible zero-width space goes before each dot of the host name,
    so neither a mail filter nor a mail program recognises it as an address to link or to visit:
    `https://logistics.ntusu.org/login` reads `logistics.ntusu.org/login`.
    """
    rest = url.split("://", 1)[-1]
    host, slash, path = rest.partition("/")
    return (host.replace(".", ZERO_WIDTH_SPACE + ".") + slash + path).rstrip("/")


def fmt_date(value: date) -> str:
    """NTUSU house style for dates in emails: `3 Nov 2020`."""
    return f"{value.day} {value:%b} {value.year}"


def render(content: EmailContent, *, category_key: str | None, to_user: bool) -> tuple[str, str]:
    """Return (text, html). `to_user` says the recipient has an account (so can change prefs)."""
    site = SiteSettings.load()
    context = {
        "content": content,
        "organisation": site.organisation_name,
        "operations_email": site.operations_email,
        "settings_url": link("/settings/notifications"),
        "show_preferences": bool(category_key) and to_user,
        "banner_cid": BANNER_CID,
        "app_url": link("/"),
        # With links off, the site's address is written out once (written_address), with no path,
        # and the settings line names no address: NTU's mail filter dropped a message that named a
        # page (`.../loans/1`) and the settings page, and delivered the same message without them.
        "links": settings.EMAIL_LINKS,
        "site_address": written_address(link("/")),
    }
    return (
        render_to_string("notifications/email.txt", context),
        render_to_string("notifications/email.html", context),
    )
