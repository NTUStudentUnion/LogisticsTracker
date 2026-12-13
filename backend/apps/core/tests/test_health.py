import pytest
from django.urls import reverse

from apps.core.models import SiteSettings


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "path"), [("health", "/healthz"), ("health-api", "/api/health")])
def test_health_reports_ok_at_both_paths(client, name, path):
    # /api/health exists because Cloud Run reserves some paths that end in "z" (see config/urls.py).
    assert reverse(name) == path
    response = client.get(path)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_health_only_answers_get(client):
    assert client.post("/api/health").status_code == 405


PROBE_HOSTS = [
    "169.254.8.129:8080",  # what a platform probe may send: an address and a port
    "10.0.0.7",
    "evil.example",
    "",  # no Host at all (the client's SERVER_NAME is used)
]


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/healthz", "/api/health"])
@pytest.mark.parametrize("host", PROBE_HOSTS)
def test_health_answers_whatever_host_a_probe_sends(client, settings, path, host):
    # Cloud Run does not document the Host of its probes, and Django answers a Host that is not in
    # ALLOWED_HOSTS with 400 before any view runs (apps/core/middleware.py).
    settings.ALLOWED_HOSTS = ["logistics.example.test"]
    response = client.get(path, HTTP_HOST=host)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/api/v1/me/", "/api/auth/me", "/", "/api/mcp"])
def test_every_other_path_still_checks_the_host(client, settings, path):
    # The exemption is for the two health paths only: nothing else is reachable with a foreign Host.
    settings.ALLOWED_HOSTS = ["logistics.example.test"]
    assert client.get(path, HTTP_HOST="169.254.8.129:8080").status_code == 400


@pytest.mark.django_db
def test_health_with_a_foreign_host_still_only_answers_get(client, settings):
    settings.ALLOWED_HOSTS = ["logistics.example.test"]
    assert client.post("/api/health", HTTP_HOST="169.254.8.129:8080").status_code == 405


@pytest.mark.django_db
def test_health_with_a_foreign_host_reports_a_database_that_does_not_answer(
    client, settings, monkeypatch
):
    settings.ALLOWED_HOSTS = ["logistics.example.test"]

    def broken_cursor(*args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr("apps.core.views.connection.cursor", broken_cursor)
    response = client.get("/api/health", HTTP_HOST="169.254.8.129:8080")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_health_check_middleware_sits_before_the_host_is_read():
    from django.conf import settings

    middleware = settings.MIDDLEWARE
    ours = middleware.index("apps.core.middleware.HealthCheckMiddleware")
    assert ours < middleware.index("django.middleware.common.CommonMiddleware")
    assert ours > middleware.index("django.middleware.security.SecurityMiddleware")


@pytest.mark.django_db
def test_site_settings_is_a_singleton():
    first = SiteSettings.load()
    second = SiteSettings.load()
    assert first.pk == second.pk == 1
    assert SiteSettings.objects.count() == 1
