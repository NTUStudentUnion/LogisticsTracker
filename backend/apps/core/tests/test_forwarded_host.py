import pytest
from django.conf import settings as django_settings
from django.test import RequestFactory

from apps.accounts import services  # noqa: F401  (keeps app registry loaded)


def test_x_forwarded_host_is_off():
    assert django_settings.USE_X_FORWARDED_HOST is False


def test_a_forged_x_forwarded_host_does_not_change_get_host(settings):
    settings.ALLOWED_HOSTS = ["logistics.example.test", "other.example.test"]
    request = RequestFactory().get(
        "/", HTTP_HOST="logistics.example.test", HTTP_X_FORWARDED_HOST="other.example.test"
    )
    assert request.get_host() == "logistics.example.test"


@pytest.mark.django_db
def test_a_csrf_protected_write_works_as_the_dev_proxy_sends_it(settings, make_user):
    # Vite proxies with changeOrigin off and no xfwd: Django sees the browser's own Host
    # (localhost:5173) and Origin (http://localhost:5173), and no X-Forwarded-Host.
    from django.test import Client

    make_user("w@example.com")
    settings.DEV_LOGIN_ENABLED = True
    settings.ALLOWED_HOSTS = ["localhost"]
    client = Client(enforce_csrf_checks=True)
    host = {"HTTP_HOST": "localhost:5173", "HTTP_ORIGIN": "http://localhost:5173"}
    client.get("/api/auth/config", **host)
    token = client.cookies["csrftoken"].value
    response = client.post(
        "/api/auth/dev/login",
        {"email": "w@example.com"},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
        **host,
    )
    assert response.status_code == 200, response.content
    # Now a write that is protected by CSRF and the session, as the SPA makes it.
    token = client.cookies["csrftoken"].value
    patch = {"display_name": "Wendy"}
    ok = client.patch(
        "/api/v1/me/", patch, content_type="application/json", HTTP_X_CSRFTOKEN=token, **host
    )
    assert ok.status_code == 200, ok.content
    no_token = client.patch("/api/v1/me/", patch, content_type="application/json", **host)
    assert no_token.status_code == 403
    wrong_origin = client.patch(
        "/api/v1/me/",
        patch,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
        HTTP_HOST="localhost:5173",
        HTTP_ORIGIN="http://evil.example",
    )
    assert wrong_origin.status_code == 403
