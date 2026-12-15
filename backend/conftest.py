"""Shared pytest fixtures."""

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.seed import seed_roles
from apps.catalog.models import Committee
from apps.catalog.seed import seed_catalog
from config.media import FILESYSTEM, media_storage


@pytest.fixture(autouse=True)
def isolate_environment(settings, tmp_path):
    """Tests must not depend on the container's environment: pin the settings that vary."""
    settings.DEV_LOGIN_ENABLED = False
    settings.MS_TENANT_ID = ""
    settings.MS_EXTRA_TENANT_IDS = ()
    settings.MS_CLIENT_ID = ""
    settings.MS_CLIENT_CERTIFICATE = ""
    settings.INITIAL_ADMIN_EMAIL = ""
    settings.EMAIL_TRANSPORT = "console"
    # Photos go to a throwaway directory, whatever MEDIA_BACKEND / MEDIA_ROOT the environment says
    # (a developer's GCS settings must never make a test touch a real bucket).
    settings.STORAGES = {**settings.STORAGES, "default": media_storage(FILESYSTEM)}
    settings.MEDIA_ROOT = str(tmp_path / "media")


@pytest.fixture
def seeded(db):
    """Default roles, committees, locations and conditions, as a fresh install has them."""
    seed_roles()
    seed_catalog()


@pytest.fixture
def make_user(seeded):
    """Create a user: `make_user("osc@x.sg", role="OSC Staff", committees=["OSC"])`."""

    def _make(email="member@example.com", role="Committee Member", committees=(), **extra):
        display_name = extra.pop("display_name", email.split("@")[0])
        user = User.objects.create_user(
            email, display_name, role=Role.objects.get(name=role), **extra
        )
        if committees:
            user.committees.set(Committee.objects.filter(name__in=committees))
        return user

    return _make


@pytest.fixture
def today():
    return timezone.localdate()


@pytest.fixture
def member(make_user):
    """A committee member of WIC (can request for their own committee only)."""
    return make_user("member@example.com", committees=["WIC"], display_name="Wendy Member")


@pytest.fixture
def staff(make_user):
    """OSC staff: can decide, hand over and record for every committee."""
    return make_user("staff@example.com", role="OSC Staff", committees=["OSC"])


@pytest.fixture
def api_client():
    """Return a function that builds an API client authenticated as the given user."""

    def _client(user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return _client
