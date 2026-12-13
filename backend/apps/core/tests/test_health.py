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


@pytest.mark.django_db
def test_site_settings_is_a_singleton():
    first = SiteSettings.load()
    second = SiteSettings.load()
    assert first.pk == second.pk == 1
    assert SiteSettings.objects.count() == 1
