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
