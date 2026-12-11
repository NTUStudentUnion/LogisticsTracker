import pytest
from django.core.management import call_command

from apps.accounts.models import Role, User
from apps.catalog.models import Committee, Condition, Location


@pytest.mark.django_db
def test_seed_defaults_creates_roles_and_lists():
    call_command("seed_defaults")
    assert set(Role.objects.values_list("name", flat=True)) >= {
        "Admin",
        "OSC Manager",
        "OSC Staff",
        "Committee Member",
        "Viewer",
    }
    assert Committee.objects.filter(is_operations=True).exists()
    assert Location.objects.exists() and Condition.objects.exists()


@pytest.mark.django_db
def test_seed_defaults_is_idempotent_and_keeps_edits():
    call_command("seed_defaults")
    counts = (Role.objects.count(), Committee.objects.count(), Location.objects.count())
    Role.objects.filter(name="Viewer").update(description="Edited by an admin")
    call_command("seed_defaults")
    assert (Role.objects.count(), Committee.objects.count(), Location.objects.count()) == counts
    assert Role.objects.get(name="Viewer").description == "Edited by an admin"


@pytest.mark.django_db
def test_seed_defaults_invites_the_initial_admin_once(settings):
    settings.INITIAL_ADMIN_EMAIL = "first.admin@example.com"
    call_command("seed_defaults")
    admin = User.objects.get(email="first.admin@example.com")
    assert admin.role.grants_all and admin.invitation_pending
    call_command("seed_defaults")
    assert User.objects.filter(email="first.admin@example.com").count() == 1
