"""How an outbox row actually leaves the building. Chosen by the EMAIL_TRANSPORT setting.

    console  log the message (handy locally)
    smtp     any SMTP server (Mailpit in dev, SES/SendGrid/Mailgun/M365 in production)
    graph    Microsoft Graph `sendMail` as a mailbox in your tenant, using the same Entra app
             registration as sign-in (needs the Mail.Send *application* permission, admin-consented)

A transport raises `TransportError` for anything that should be retried later.
"""

import logging
from email.utils import formataddr
from functools import lru_cache
from typing import Protocol

import msal
import requests
from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from apps.core.models import SiteSettings

from .models import EmailMessage

logger = logging.getLogger(__name__)

GRAPH_SCOPE = ["https://graph.microsoft.com/.default"]
GRAPH_SEND_URL = "https://graph.microsoft.com/v1.0/users/{sender}/sendMail"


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


@lru_cache(maxsize=1)
def _graph_app() -> msal.ConfidentialClientApplication:
    return msal.ConfidentialClientApplication(
        settings.MS_CLIENT_ID,
        client_credential=settings.MS_CLIENT_SECRET,
        authority=f"https://login.microsoftonline.com/{settings.MS_TENANT_ID}",
    )


def graph_token() -> str:
    """App-only token for Microsoft Graph. MSAL caches it until shortly before expiry."""
    result = _graph_app().acquire_token_for_client(scopes=GRAPH_SCOPE)
    token = result.get("access_token")
    if not token:
        raise TransportError(f"Could not get a Graph token: {result.get('error_description')}")
    return token


class GraphTransport:
    def send(self, message: EmailMessage) -> None:
        if not (settings.MS_TENANT_ID and settings.MS_CLIENT_ID and settings.MS_CLIENT_SECRET):
            raise TransportError(
                "Graph email needs MS_TENANT_ID, MS_CLIENT_ID and MS_CLIENT_SECRET."
            )
        payload = {
            "message": {
                "subject": message.subject,
                "body": {"contentType": "HTML", "content": message.body_html},
                "toRecipients": [
                    {"emailAddress": {"address": message.to_email, "name": message.to_name}}
                ],
                "replyTo": [{"emailAddress": {"address": a}} for a in _reply_to()],
            },
            "saveToSentItems": False,
        }
        try:
            response = requests.post(
                GRAPH_SEND_URL.format(sender=settings.EMAIL_FROM_ADDRESS),
                json=payload,
                headers={"Authorization": f"Bearer {graph_token()}"},
                timeout=20,
            )
        except requests.RequestException as exc:
            raise TransportError(f"Graph request failed: {exc}") from exc
        if response.status_code != 202:
            raise TransportError(
                f"Graph sendMail returned {response.status_code}: {response.text[:300]}"
            )


TRANSPORTS = {"console": ConsoleTransport, "smtp": SmtpTransport, "graph": GraphTransport}


def get_transport() -> Transport:
    try:
        return TRANSPORTS[settings.EMAIL_TRANSPORT]()
    except KeyError as exc:
        raise TransportError(
            f"Unknown EMAIL_TRANSPORT {settings.EMAIL_TRANSPORT!r}. "
            f"Use one of: {', '.join(sorted(TRANSPORTS))}."
        ) from exc
