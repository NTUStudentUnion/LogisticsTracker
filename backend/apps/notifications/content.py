"""Email content as structured data, rendered into one branded HTML layout and a plain-text twin.

Events describe *what to say* (heading, paragraphs, a few label/value rows, one button); the
layout lives in templates/notifications/email.{html,txt}. That keeps every email consistent with
the NTUSU brand and means no per-event template files.
"""

from dataclasses import dataclass, field
from datetime import date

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
        "logo_url": link("/brand/ntusu-lockup-1-light.png"),
        "app_url": link("/"),
    }
    return (
        render_to_string("notifications/email.txt", context),
        render_to_string("notifications/email.html", context),
    )
