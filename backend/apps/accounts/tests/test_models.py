import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from apps.accounts.models import Role, Theme, User
from apps.accounts.permissions import PERMISSION_CODES
from apps.accounts.scope import can_act_for_committee, scope_to_committees
from apps.accounts.seed import seed_initial_admin, seed_roles
from apps.catalog.models import Committee


@pytest.mark.django_db
def test_seeded_roles_only_use_registered_permissions():
    seed_roles()
    for role in Role.objects.all():
        role.full_clean()  # raises on unknown permission codes
    assert Role.objects.get(name="Admin").effective_permissions == PERMISSION_CODES


@pytest.mark.django_db
def test_role_rejects_unknown_permission_codes():
    role = Role(name="Odd", permissions=["inventory.view", "nope.nothing"])
    with pytest.raises(ValidationError):
        role.full_clean()


@pytest.mark.django_db
def test_email_is_normalised_and_unique_case_insensitively(make_user):
    user = make_user("  Ada.Lovelace@Example.COM ")
    assert user.email == "ada.lovelace@example.com"
    with pytest.raises(IntegrityError):
        make_user("ADA.LOVELACE@example.com")


@pytest.mark.django_db
def test_theme_choices_and_default(make_user):
    assert [value for value, _ in Theme.choices] == ["system", "light", "dark"]
    user = make_user("t@example.com")
    assert user.theme == Theme.SYSTEM
    user.theme = "sepia"
    with pytest.raises(ValidationError) as error:
        user.full_clean(exclude=["password"])
    assert "theme" in error.value.message_dict


@pytest.mark.django_db
def test_permissions_follow_role_and_active_flag(make_user):
    member = make_user("m@example.com", role="Committee Member")
    assert member.has_permission("loans.request")
    assert not member.has_permission("loans.manage")
    member.is_active = False
    del member.__dict__["permission_codes"]
    assert member.permission_codes == frozenset()


@pytest.mark.django_db
def test_new_users_are_pending_until_microsoft_binds(make_user):
    assert make_user("new@example.com").invitation_pending is True


@pytest.mark.django_db
def test_committee_scope(make_user):
    wic = Committee.objects.get(name="WIC")
    member = make_user("w@example.com", committees=["WIC"])
    staff = make_user("s@example.com", role="OSC Staff")

    qs = Committee.objects.all()
    scoped = scope_to_committees(member, qs, view_all="loans.view_all", committee_field="pk")
    assert list(scoped) == [wic]
    everything = scope_to_committees(staff, qs, view_all="loans.view_all", committee_field="pk")
    assert everything.count() == Committee.objects.count() > 1

    assert can_act_for_committee(member, wic.id, manage="loans.manage")
    other = Committee.objects.exclude(pk=wic.pk).first()
    assert not can_act_for_committee(member, other.id, manage="loans.manage")
    assert can_act_for_committee(staff, other.id, manage="loans.manage")


@pytest.mark.django_db
def test_initial_admin_is_invited_once(settings, seeded):
    settings.INITIAL_ADMIN_EMAIL = "Boss@Example.com"
    admin = seed_initial_admin()
    assert admin.email == "boss@example.com"
    assert admin.role.grants_all
    assert seed_initial_admin() is None  # an active admin now exists
    assert User.objects.count() == 1
