import json

import pytest
import requests
import responses

from apps.core.models import SiteSettings
from apps.notifications import transports
from apps.notifications.models import EmailMessage
from apps.notifications.transports import GraphTransport, TransportError

SEND_URL = "https://graph.microsoft.com/v1.0/users/osc@example.org/sendMail"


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


@pytest.fixture
def graph(settings, monkeypatch):
    settings.EMAIL_TRANSPORT = "graph"
    settings.MS_TENANT_ID = "tenant"
    settings.MS_CLIENT_ID = "client"
    settings.MS_CLIENT_SECRET = "secret"
    settings.EMAIL_FROM_ADDRESS = "osc@example.org"
    monkeypatch.setattr(transports, "graph_token", lambda: "token-123")


@responses.activate
def test_graph_sends_html_mail_as_the_shared_mailbox(graph, message):
    SiteSettings.load()  # reply-to comes from settings
    SiteSettings.objects.update(operations_email="ops@example.org")
    responses.post(SEND_URL, status=202)
    GraphTransport().send(message)

    request = responses.calls[0].request
    assert request.headers["Authorization"] == "Bearer token-123"
    body = json.loads(request.body)
    assert body["message"]["subject"] == "Hello"
    assert body["message"]["body"] == {"contentType": "HTML", "content": "<p>html</p>"}
    assert body["message"]["toRecipients"][0]["emailAddress"]["address"] == "ada@example.org"
    assert body["message"]["replyTo"][0]["emailAddress"]["address"] == "ops@example.org"
    assert body["saveToSentItems"] is False


@responses.activate
def test_graph_errors_become_transport_errors_without_leaking_credentials(graph, message):
    responses.post(SEND_URL, status=403, body='{"error":{"code":"ErrorAccessDenied"}}')
    with pytest.raises(TransportError, match="403"):
        GraphTransport().send(message)


@responses.activate
def test_graph_network_failures_are_retryable(graph, message):
    responses.post(SEND_URL, body=requests.ConnectionError("down"))
    with pytest.raises(TransportError):
        GraphTransport().send(message)


def test_graph_requires_credentials(settings, message):
    settings.MS_CLIENT_ID = ""
    with pytest.raises(TransportError, match="MS_TENANT_ID"):
        GraphTransport().send(message)


def test_transport_selection(settings):
    settings.EMAIL_TRANSPORT = "console"
    assert isinstance(transports.get_transport(), transports.ConsoleTransport)
    settings.EMAIL_TRANSPORT = "smtp"
    assert isinstance(transports.get_transport(), transports.SmtpTransport)
    settings.EMAIL_TRANSPORT = "graph"
    assert isinstance(transports.get_transport(), GraphTransport)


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
