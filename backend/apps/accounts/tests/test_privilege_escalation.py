"""What you hold is all you may give out: users.manage and roles.manage cannot lift themselves.

The confirmed case is the first test: an OSC Manager (who holds `users.manage`) patched their own
user to the Admin role and got `200`. The rest close the class: inviting as Admin, taking over a
pending Admin invitation by editing its address, deactivating an Admin, and the same ideas for
`roles.manage`. Alongside them, what must keep working.
"""

import pytest

from apps.accounts.models import Role, User
from apps.accounts.permissions import IMPLIES, PERMISSION_CODES, with_implied
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee


@pytest.fixture
def admin(make_user):
    return make_user("admin@example.com", role="Admin", microsoft_oid="oid-admin")


@pytest.fixture
def manager(make_user):
    """OSC Manager: holds users.manage (and no roles.manage)."""
    return make_user("manager@example.com", role="OSC Manager", microsoft_oid="oid-manager")


def role_id(name):
    return Role.objects.get(name=name).id


def patch_user(client, user, **body):
    return client.patch(f"/api/v1/users/{user.id}/", body, format="json")


def codes_of(response):
    return response.json().get("code")


# --- users.manage: the confirmed request and its variants -------------------------------------
@pytest.mark.django_db
def test_a_manager_cannot_make_themselves_admin(manager, api_client):
    response = patch_user(api_client(manager), manager, role=role_id("Admin"))
    assert response.status_code == 403, response.json()
    assert codes_of(response) == "own_role"
    manager.refresh_from_db()
    assert manager.role.name == "OSC Manager"
    assert not AuditEntry.objects.filter(action="user.updated", entity_id=manager.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Viewer", "OSC Staff", "Committee Member"])
def test_nobody_may_change_their_own_role_even_to_a_lower_one(manager, api_client, name):
    response = patch_user(api_client(manager), manager, role=role_id(name))
    assert response.status_code == 403
    assert codes_of(response) == "own_role"


@pytest.mark.django_db
def test_an_admin_cannot_change_their_own_role_either(admin, make_user, api_client):
    make_user("second@example.com", role="Admin")
    response = patch_user(api_client(admin), admin, role=role_id("Viewer"))
    assert response.status_code == 403
    assert codes_of(response) == "own_role"
    admin.refresh_from_db()
    assert admin.role.grants_all


@pytest.mark.django_db
def test_a_full_update_of_yourself_with_your_own_role_still_works(manager, api_client):
    wic = Committee.objects.get(name="WIC")
    response = api_client(manager).put(
        f"/api/v1/users/{manager.id}/",
        {
            "email": manager.email,
            "display_name": "Renamed",
            "role": manager.role_id,
            "committees": [wic.id],
            "is_active": True,
        },
        format="json",
    )
    assert response.status_code == 200, response.json()


@pytest.mark.django_db
def test_a_manager_cannot_invite_an_admin(manager, api_client):
    response = api_client(manager).post(
        "/api/v1/users/",
        {"email": "friend@example.com", "display_name": "Friend", "role": role_id("Admin")},
        format="json",
    )
    assert response.status_code == 403, response.json()
    assert codes_of(response) == "role_not_grantable"
    assert not User.objects.filter(email="friend@example.com").exists()


@pytest.mark.django_db
def test_a_manager_cannot_hand_out_a_role_that_holds_more_than_they_do(
    manager, make_user, api_client
):
    mighty = Role.objects.create(name="Mighty", permissions=["inventory.view", "roles.manage"])
    target = make_user("member@example.com")
    client = api_client(manager)
    invite = client.post(
        "/api/v1/users/",
        {"email": "new@example.com", "display_name": "New", "role": mighty.id},
        format="json",
    )
    assert invite.status_code == 403
    assert not User.objects.filter(email="new@example.com").exists()
    promote = patch_user(client, target, role=mighty.id)
    assert promote.status_code == 403
    target.refresh_from_db()
    assert target.role.name == "Committee Member"


@pytest.mark.django_db
def test_a_manager_cannot_promote_someone_to_admin(manager, make_user, api_client):
    target = make_user("member@example.com")
    response = patch_user(api_client(manager), target, role=role_id("Admin"))
    assert response.status_code == 403
    target.refresh_from_db()
    assert not target.role.grants_all


@pytest.mark.django_db
def test_a_manager_cannot_take_over_a_pending_admin_invitation(manager, make_user, api_client):
    pending = make_user("boss@example.com", role="Admin")  # invited, has not signed in
    assert pending.invitation_pending
    client = api_client(manager)
    response = patch_user(client, pending, email="mine@example.com")
    assert response.status_code == 403, response.json()
    assert codes_of(response) == "user_not_manageable"
    pending.refresh_from_db()
    assert pending.email == "boss@example.com"
    # Nor by deleting the invitation and inviting the address again as someone else.
    assert client.delete(f"/api/v1/users/{pending.id}/").status_code == 403
    assert User.objects.filter(pk=pending.pk).exists()


@pytest.mark.django_db
def test_a_manager_cannot_deactivate_or_reactivate_an_admin(manager, admin, make_user, api_client):
    other = make_user("admin2@example.com", role="Admin", microsoft_oid="oid-2")
    client = api_client(manager)
    assert patch_user(client, other, is_active=False).status_code == 403
    other.refresh_from_db()
    assert other.is_active

    User.objects.filter(pk=other.pk).update(is_active=False)
    assert patch_user(client, other, is_active=True).status_code == 403
    other.refresh_from_db()
    assert not other.is_active


@pytest.mark.django_db
def test_a_manager_cannot_edit_anyone_holding_a_permission_they_lack(
    manager, make_user, api_client
):
    mighty = Role.objects.create(name="Mighty", permissions=["inventory.view", "roles.manage"])
    target = make_user("mighty@example.com", role="Mighty", microsoft_oid="oid-m")
    client = api_client(manager)
    assert patch_user(client, target, display_name="X").status_code == 403
    assert patch_user(client, target, committees=[]).status_code == 403
    assert patch_user(client, target, role=role_id("Viewer")).status_code == 403
    assert patch_user(client, target, is_active=False).status_code == 403
    target.refresh_from_db()
    assert target.role == mighty
    assert target.is_active


# --- ... and what must keep working -----------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Committee Member", "Viewer", "OSC Staff", "OSC Manager"])
def test_a_manager_can_still_invite_roles_that_hold_no_more_than_theirs(manager, api_client, name):
    response = api_client(manager).post(
        "/api/v1/users/",
        {"email": f"new-{role_id(name)}@example.com", "display_name": "New", "role": role_id(name)},
        format="json",
    )
    assert response.status_code == 201, response.json()


@pytest.mark.django_db
def test_a_manager_can_still_edit_members_and_viewers(manager, make_user, api_client):
    member = make_user("member@example.com", committees=["WIC"])
    viewer = make_user("viewer@example.com", role="Viewer", microsoft_oid="oid-v")
    itc = Committee.objects.get(name="ITC")
    client = api_client(manager)
    response = patch_user(client, member, role=role_id("Viewer"), committees=[itc.id])
    assert response.status_code == 200, response.json()
    assert patch_user(client, viewer, is_active=False).status_code == 200
    assert patch_user(client, viewer, is_active=True).status_code == 200
    assert patch_user(client, viewer, display_name="Vera").status_code == 200
    pending = make_user("pending@example.com")
    assert patch_user(client, pending, email="changed@example.com").status_code == 200
    assert client.delete(f"/api/v1/users/{pending.id}/").status_code == 204


@pytest.mark.django_db
def test_a_manager_can_give_a_custom_role_that_is_within_their_own(manager, make_user, api_client):
    lead = Role.objects.create(name="Lead", permissions=["inventory.view", "loans.manage"])
    member = make_user("member@example.com")
    response = patch_user(api_client(manager), member, role=lead.id)
    assert response.status_code == 200, response.json()


@pytest.mark.django_db
def test_an_admin_can_still_do_all_of_it(admin, make_user, api_client):
    client = api_client(admin)
    mighty = Role.objects.create(name="Mighty", permissions=["inventory.view", "roles.manage"])
    # Invite as Admin, and as a role that holds anything.
    for name, role in (("a", role_id("Admin")), ("b", mighty.id)):
        response = client.post(
            "/api/v1/users/",
            {"email": f"{name}@example.com", "display_name": "New", "role": role},
            format="json",
        )
        assert response.status_code == 201, response.json()
    # Promote, demote, re-address a pending admin, deactivate and reactivate another admin.
    member = make_user("member@example.com")
    assert patch_user(client, member, role=role_id("Admin")).status_code == 200
    assert patch_user(client, member, role=role_id("Viewer")).status_code == 200
    pending_admin = User.objects.get(email="a@example.com")
    assert patch_user(client, pending_admin, email="a2@example.com").status_code == 200
    assert patch_user(client, pending_admin, is_active=False).status_code == 200
    assert patch_user(client, pending_admin, is_active=True).status_code == 200
    assert client.delete(f"/api/v1/users/{pending_admin.id}/").status_code == 204


@pytest.mark.django_db
def test_the_last_admin_protection_is_still_there(admin, make_user, api_client):
    other = make_user("admin2@example.com", role="Admin", microsoft_oid="oid-2")
    client = api_client(admin)
    assert patch_user(client, admin, is_active=False).status_code == 400  # not yourself
    assert patch_user(client, other, role=role_id("Viewer")).status_code == 200  # two admins: fine
    # The admin is now the only one, and cannot be removed by anyone who may touch them at all.
    back = make_user("admin3@example.com", role="Admin", microsoft_oid="oid-3")
    assert patch_user(api_client(back), admin, is_active=False).status_code == 200
    assert patch_user(api_client(back), back, is_active=False).status_code == 400


# --- roles.manage -----------------------------------------------------------------------------
@pytest.fixture
def role_keeper(make_user):
    """Holds roles.manage and users.manage, and a few other permissions, but not everything."""
    role = Role.objects.create(
        name="Role keeper",
        permissions=["inventory.view", "loans.view_all", "users.manage", "roles.manage"],
    )
    return make_user("keeper@example.com", role=role.name, microsoft_oid="oid-keeper")


@pytest.mark.django_db
def test_roles_manage_cannot_widen_the_role_the_holder_has(role_keeper, api_client):
    role = role_keeper.role
    response = api_client(role_keeper).patch(
        f"/api/v1/roles/{role.id}/",
        {"permissions": [*role.permissions, "settings.manage", "audit.view"]},
        format="json",
    )
    assert response.status_code == 403, response.json()
    assert codes_of(response) == "permission_not_grantable"
    role.refresh_from_db()
    assert "settings.manage" not in role.permissions


@pytest.mark.django_db
def test_roles_manage_cannot_create_a_role_with_permissions_the_holder_lacks(
    role_keeper, api_client
):
    response = api_client(role_keeper).post(
        "/api/v1/roles/",
        {"name": "Everything", "permissions": ["inventory.view", "catalog.manage"]},
        format="json",
    )
    assert response.status_code == 403
    assert not Role.objects.filter(name="Everything").exists()


@pytest.mark.django_db
def test_roles_manage_cannot_edit_a_role_holding_permissions_the_holder_lacks(
    role_keeper, api_client
):
    staff = Role.objects.get(name="OSC Staff")
    client = api_client(role_keeper)
    # Not even to narrow it, rename it or describe it differently.
    assert (
        client.patch(
            f"/api/v1/roles/{staff.id}/", {"permissions": ["inventory.view"]}, format="json"
        ).status_code
        == 403
    )
    assert (
        client.patch(f"/api/v1/roles/{staff.id}/", {"description": "x"}, format="json").status_code
        == 403
    )
    admin_role = Role.objects.get(grants_all=True)
    assert (
        client.patch(
            f"/api/v1/roles/{admin_role.id}/", {"description": "x"}, format="json"
        ).status_code
        == 403
    )
    staff.refresh_from_db()
    assert "loans.manage" in staff.permissions


@pytest.mark.django_db
def test_roles_manage_can_still_manage_roles_within_what_the_holder_holds(role_keeper, api_client):
    client = api_client(role_keeper)
    created = client.post(
        "/api/v1/roles/",
        {"name": "Counter", "permissions": ["inventory.view", "loans.view_all"]},
        format="json",
    )
    assert created.status_code == 201, created.json()
    role_pk = created.json()["id"]
    assert (
        client.patch(
            f"/api/v1/roles/{role_pk}/", {"permissions": ["users.manage"]}, format="json"
        ).status_code
        == 200
    )
    # Their own role can be narrowed (it is never widened).
    own = role_keeper.role
    assert (
        client.patch(
            f"/api/v1/roles/{own.id}/",
            {"permissions": ["roles.manage", "inventory.view"]},
            format="json",
        ).status_code
        == 200
    )
    assert client.delete(f"/api/v1/roles/{role_pk}/").status_code == 204


@pytest.mark.django_db
def test_the_two_permissions_do_not_combine_into_more_than_the_holder_has(
    role_keeper, make_user, api_client
):
    """Make a bigger role, then hand it to yourself: the first step is already refused."""
    client = api_client(role_keeper)
    assert (
        client.post(
            "/api/v1/roles/",
            {"name": "Big", "permissions": ["settings.manage"]},
            format="json",
        ).status_code
        == 403
    )
    assert patch_user(client, role_keeper, role=role_id("OSC Manager")).status_code == 403


@pytest.mark.django_db
def test_an_admin_can_still_create_and_edit_any_role(admin, api_client):
    client = api_client(admin)
    created = client.post(
        "/api/v1/roles/", {"name": "All", "permissions": sorted(PERMISSION_CODES)}, format="json"
    )
    assert created.status_code == 201, created.json()
    staff = Role.objects.get(name="OSC Staff")
    assert (
        client.patch(
            f"/api/v1/roles/{staff.id}/",
            {"permissions": ["inventory.view", "audit.view"]},
            format="json",
        ).status_code
        == 200
    )


# --- what a permission includes ---------------------------------------------------------------
def test_a_narrower_permission_is_included_in_its_wider_one():
    assert with_implied({"loans.view_all"}) == {"loans.view_all", "loans.view"}
    assert with_implied({"storage.manage"}) == {"storage.manage", "storage.request"}
    assert with_implied({"inventory.view"}) == {"inventory.view"}
    # Nothing is implied that is not a real code, and nothing implies itself or an admin-only code.
    for wider, narrower in IMPLIES.items():
        assert {wider, *narrower} <= PERMISSION_CODES
        assert wider not in narrower
        assert not narrower & {"users.manage", "roles.manage", "settings.manage"}


@pytest.mark.django_db
def test_a_manager_can_give_every_seeded_role_except_admin(manager, make_user, api_client):
    client = api_client(manager)
    for index, role in enumerate(Role.objects.exclude(grants_all=True)):
        target = make_user(f"t{index}@example.com")
        response = patch_user(client, target, role=role.id)
        assert response.status_code == 200, (role.name, response.json())
