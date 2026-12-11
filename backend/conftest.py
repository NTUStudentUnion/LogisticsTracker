"""Shared pytest fixtures."""

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.seed import seed_roles
from apps.catalog.models import Committee
from apps.catalog.seed import seed_catalog


@pytest.fixture(autouse=True)
def isolate_environment(settings):
    """Tests must not depend on the container's environment: pin the settings that vary."""
    settings.DEV_LOGIN_ENABLED = False
    settings.MS_TENANT_ID = ""
    settings.MS_CLIENT_ID = ""
    settings.MS_CLIENT_SECRET = ""
    settings.INITIAL_ADMIN_EMAIL = ""
    settings.EMAIL_TRANSPORT = "console"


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
def api_client():
    """Return a function that builds an API client authenticated as the given user."""

    def _client(user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return _client
