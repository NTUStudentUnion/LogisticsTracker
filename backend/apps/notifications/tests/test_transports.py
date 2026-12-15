import pytest
from django.conf import settings as django_settings

from apps.core.models import SiteSettings
from apps.notifications import transports
from apps.notifications.models import EmailMessage
from apps.notifications.transports import TransportError


@pytest.fixture
def message(db):
    return EmailMessage.objects.create(
        to_email="ada@example.org",
        to_name="Ada",
        subject="Hello",
        body_text="plain",
        body_html="<p>html</p>",
        event="x",
    )


def test_transport_selection(settings):
    settings.EMAIL_TRANSPORT = "console"
    assert isinstance(transports.get_transport(), transports.ConsoleTransport)
    settings.EMAIL_TRANSPORT = "smtp"
    assert isinstance(transports.get_transport(), transports.SmtpTransport)


def test_the_removed_graph_transport_is_not_a_transport_and_says_so(settings):
    """A leftover `graph` is an error that names the way out, never a silent fallback."""
    settings.EMAIL_TRANSPORT = "graph"
    with pytest.raises(TransportError, match=r"removed.*smtp"):
        transports.get_transport()
    assert "graph" not in transports.TRANSPORTS


def test_settings_and_transports_agree_on_what_a_transport_is():
    # settings.py cannot import the transports (it runs first), so it keeps its own list.
    assert set(django_settings.EMAIL_TRANSPORTS) == set(transports.TRANSPORTS)


def test_smtp_waits_at_most_twenty_seconds_for_the_mail_server():
    # The guides quote this figure for a hung server (deploy/gcp/AGENTS.md and this app's).
    # Django swaps MAILERS for an in-memory mailbox under test, so read the settings module itself.
    from config import settings as settings_module

    assert settings_module.MAILERS["default"]["OPTIONS"]["timeout"] == 20


def test_smtp_failures_are_retryable_transport_errors(message, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(transports.EmailMultiAlternatives, "send", refuse)
    with pytest.raises(TransportError, match="SMTP send failed"):
        transports.SmtpTransport().send(message)


def test_smtp_replies_go_to_the_operations_address(message):
    from django.core import mail

    SiteSettings.load()
    SiteSettings.objects.update(operations_email="ops@example.org")
    transports.SmtpTransport().send(message)
    assert mail.outbox[0].reply_to == ["ops@example.org"]


# --- SMTP: the banner travels inside the email -------------------------------------------------
def test_smtp_puts_the_banner_the_html_names_beside_the_html(message):
    from django.core import mail

    from apps.notifications.content import BANNER_CID, banner_png

    message.body_html = f'<p><img src="cid:{BANNER_CID}" alt=""></p>'
    transports.SmtpTransport().send(message)
    msg = mail.outbox[0].message()
    assert [part.get_content_type() for part in msg.walk()] == [
        "multipart/alternative",
        "text/plain",
        "multipart/related",
        "text/html",
        "image/png",
    ]
    image = next(part for part in msg.walk() if part.get_content_type() == "image/png")
    assert image["Content-ID"] == f"<{BANNER_CID}>"
    assert image.get_content_disposition() == "inline"
    assert image.get_content() == banner_png()


def test_the_banner_is_drawn_at_three_times_the_size_the_email_shows_it():
    import re
    from pathlib import Path

    from apps.notifications.content import banner_png

    template = (
        Path(transports.__file__).with_name("templates") / "notifications" / "email.html"
    ).read_text(encoding="utf-8")
    tag = re.search(r'<img src="cid:[^>]*>', template).group(0)
    shown = tuple(int(re.search(rf'{side}="(\d+)"', tag).group(1)) for side in ("width", "height"))
    png = banner_png()
    drawn = (int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big"))
    assert drawn == (shown[0] * 3, shown[1] * 3)
    assert f"width:{shown[0]}px;height:{shown[1]}px" in tag
    # Transparent (PNG colour type 6, RGBA), so a mail program's dark mode can change the colour
    # behind it; the header cell supplies the brand blue.
    assert png[25] == 6


def test_smtp_leaves_mail_that_does_not_name_the_banner_as_it_was(message):
    from django.core import mail

    transports.SmtpTransport().send(message)
    types = [part.get_content_type() for part in mail.outbox[0].message().walk()]
    assert types == ["multipart/alternative", "text/plain", "text/html"]


# --- SMTP: a display name is data, and must stay one name on one address ---------------------
NAMES = [
    "Tan, Wei Ming",
    "Lee; Ah Kow",
    'Ada "The Boss" Lovelace',
    "Ada <ada@elsewhere.example>",
    "陳 大文",
    "Zoë O'Brien",
    "Bob <bob@evil.example>, Eve",
    "Line\r\nBreak",
]


def _smtp_message(name):
    return EmailMessage.objects.create(
        to_email="ada@example.org",
        to_name=name,
        subject="Hello",
        body_text="plain",
        body_html="<p>html</p>",
        event="x",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("name", NAMES)
def test_smtp_sends_one_recipient_whatever_the_display_name_holds(settings, name):
    from email import message_from_bytes, policy
    from email.utils import getaddresses

    from django.core import mail

    settings.EMAIL_FROM_NAME = "Logistics, Tracker; NTUSU"
    settings.EMAIL_FROM_ADDRESS = "logistics@example.org"
    transports.SmtpTransport().send(_smtp_message(name))

    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sent.to == [transports._recipient(_smtp_message(name))]
    # What goes over the wire: parse it back and see exactly one recipient and one sender.
    parsed = message_from_bytes(sent.message().as_bytes(), policy=policy.compat32)
    assert [a for _, a in getaddresses([parsed["To"]])] == ["ada@example.org"]
    assert [a for _, a in getaddresses([parsed["From"]])] == ["logistics@example.org"]


@pytest.mark.django_db
def test_smtp_keeps_a_comma_in_the_name_as_part_of_the_name():
    from email.utils import getaddresses

    from django.core import mail

    transports.SmtpTransport().send(_smtp_message("Tan, Wei Ming"))
    assert getaddresses(mail.outbox[0].message()["To"].split("\n")) == [
        ("Tan, Wei Ming", "ada@example.org")
    ]


@pytest.mark.django_db
def test_a_name_made_to_look_like_a_second_recipient_is_still_one_recipient():
    from email.utils import getaddresses

    from django.core import mail

    transports.SmtpTransport().send(_smtp_message("Eve <eve@evil.example>, Mallory"))
    header = mail.outbox[0].message()["To"]
    assert [a for _, a in getaddresses([header])] == ["ada@example.org"]
    assert len(mail.outbox[0].to) == 1


@pytest.mark.django_db
def test_a_name_without_a_name_is_just_the_address():
    assert transports._recipient(_smtp_message("")) == "ada@example.org"
