"""How an outbox row actually leaves the building. Chosen by the EMAIL_TRANSPORT setting.

    console  log the message (handy locally)
    smtp     any SMTP server (Mailpit in dev, Amazon SES on Google Cloud). The connection's
             timeout is `MAILERS["default"]["OPTIONS"]["timeout"]` in settings: 20 seconds.

Microsoft Graph `sendMail` was a third transport until 15 Dec 2026 and has been removed; settings.py
refuses to start in production with `EMAIL_TRANSPORT=graph` (or any other unknown value).

A transport raises `TransportError` for anything that should be retried later.
"""

import logging
from email.utils import formataddr
from typing import Protocol

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from apps.core.models import SiteSettings

from .models import EmailMessage

logger = logging.getLogger(__name__)


class TransportError(Exception):
    pass


class Transport(Protocol):
    def send(self, message: EmailMessage) -> None: ...


def _address(name: str, address: str) -> str:
    """`Name <address>` with the name quoted or encoded as RFC 5322 needs.

    A name is data (people type their own): pasted together by hand, a comma or semicolon in it
    makes the header several addresses and Django refuses the message. `formataddr` quotes and
    escapes, so whatever the name holds stays one display name on one address. Line breaks are
    turned into spaces first (a header cannot carry them).
    """
    name = " ".join(name.split())
    return formataddr((name, address)) if name else address


def _from_header() -> str:
    return _address(settings.EMAIL_FROM_NAME, settings.EMAIL_FROM_ADDRESS)


def _reply_to() -> list[str]:
    address = SiteSettings.load().operations_email
    return [address] if address else []


class ConsoleTransport:
    def send(self, message: EmailMessage) -> None:
        logger.info(
            "EMAIL to=%s subject=%r event=%s\n%s",
            message.to_email,
            message.subject,
            message.event,
            message.body_text,
        )


class SmtpTransport:
    def send(self, message: EmailMessage) -> None:
        try:
            email = EmailMultiAlternatives(
                subject=message.subject,
                body=message.body_text,
                from_email=_from_header(),
                to=[_recipient(message)],
                reply_to=_reply_to() or None,
            )
            email.attach_alternative(message.body_html, "text/html")
            email.send()  # uses the "default" entry of settings.MAILERS
        except Exception as exc:
            raise TransportError(f"SMTP send failed: {exc}") from exc


def _recipient(message: EmailMessage) -> str:
    return _address(message.to_name, message.to_email)


# The values EMAIL_TRANSPORT may hold. config/settings.py refuses to start in production with any
# other (a leftover "graph" included), and a test holds that list equal to this one.
TRANSPORTS = {"console": ConsoleTransport, "smtp": SmtpTransport}


def get_transport() -> Transport:
    try:
        return TRANSPORTS[settings.EMAIL_TRANSPORT]()
    except KeyError as exc:
        raise TransportError(
            f"Unknown EMAIL_TRANSPORT {settings.EMAIL_TRANSPORT!r}. "
            f"Use one of: {', '.join(sorted(TRANSPORTS))}. "
            "(The Microsoft Graph transport, 'graph', was removed on 15 Dec 2026: use 'smtp'.)"
        ) from exc
