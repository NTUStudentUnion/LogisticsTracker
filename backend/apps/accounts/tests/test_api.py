import pytest

from apps.accounts.models import Role, User
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee


@pytest.fixture
def admin(make_user):
    return make_user("admin@example.com", role="Admin")


# --- Users -------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_only_user_managers_can_use_the_users_api(make_user, api_client):
    member = make_user("m@example.com")
    staff = make_user("s@example.com", role="OSC Staff")
    for user in (member, staff):
        assert api_client(user).get("/api/v1/users/").status_code == 403
    assert api_client().get("/api/v1/users/").status_code == 401


@pytest.mark.django_db
def test_inviting_a_user(admin, api_client):
    wic = Committee.objects.get(name="WIC")
    role = Role.objects.get(name="Committee Member")
    response = api_client(admin).post(
        "/api/v1/users/",
        {
            "email": "New.Person@Example.com",
            "display_name": "New Person",
            "role": role.id,
            "committees": [wic.id],
        },
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["email"] == "new.person@example.com"
    assert body["invitation_pending"] is True
    user = User.objects.get(email="new.person@example.com")
    assert user.invited_by == admin
    assert list(user.committees.all()) == [wic]
    assert AuditEntry.objects.filter(action="user.created", entity_id=user.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("body", [{}, {"display_name": ""}, {"display_name": "   "}])
def test_inviting_without_a_name_guesses_one_from_the_email(admin, api_client, body):
    role = Role.objects.get(name="Committee Member")
    response = api_client(admin).post(
        "/api/v1/users/", {"email": "#lim.jia.jun@e.ntu.edu.sg", "role": role.id, **body}
    )
    assert response.status_code == 201, response.json()
    assert response.json()["display_name"] == "Lim Jia Jun"
    assert response.json()["display_name_confirmed"] is False
    user = User.objects.get(email="#lim.jia.jun@e.ntu.edu.sg")
    assert (user.display_name, user.display_name_confirmed) == ("Lim Jia Jun", False)


@pytest.mark.django_db
def test_inviting_with_a_name_counts_as_chosen(admin, api_client):
    role = Role.objects.get(name="Committee Member")
    response = api_client(admin).post(
        "/api/v1/users/", {"email": "jt@example.com", "display_name": " Jia Jun ", "role": role.id}
    )
    assert response.status_code == 201, response.json()
    user = User.objects.get(email="jt@example.com")
    assert (user.display_name, user.display_name_confirmed) == ("Jia Jun", True)


@pytest.mark.django_db
def test_an_administrator_naming_someone_counts_as_chosen(admin, make_user, api_client):
    user = make_user("john.tan@example.com", display_name="")
    assert user.display_name_confirmed is False
    client = api_client(admin)
    # Saving the form with the suggestion untouched does not choose it for them.
    client.patch(
        f"/api/v1/users/{user.pk}/", {"display_name": "John Tan", "phone": "9"}, format="json"
    )
    user.refresh_from_db()
    assert user.display_name_confirmed is False
    client.patch(f"/api/v1/users/{user.pk}/", {"display_name": "Johnny"}, format="json")
    user.refresh_from_db()
    assert (user.display_name, user.display_name_confirmed) == ("Johnny", True)


@pytest.mark.django_db
def test_clearing_a_name_hands_the_choice_back(admin, make_user, api_client):
    user = make_user("john.tan@example.com", display_name="Johnny")
    response = api_client(admin).patch(
        f"/api/v1/users/{user.pk}/", {"display_name": ""}, format="json"
    )
    assert response.status_code == 200, response.json()
    user.refresh_from_db()
    assert (user.display_name, user.display_name_confirmed) == ("John Tan", False)


@pytest.mark.django_db
def test_saving_the_suggested_name_at_first_sign_in_confirms_it(make_user, api_client):
    user = make_user("john.tan@example.com", display_name="")
    client = api_client(user)
    response = client.patch("/api/v1/me/", {"display_name": "John Tan"}, format="json")
    assert response.status_code == 200, response.json()
    assert response.json()["display_name_confirmed"] is True
    user.refresh_from_db()
    assert (user.display_name, user.display_name_confirmed) == ("John Tan", True)
    # Unchanged, so nothing to audit.
    assert not AuditEntry.objects.filter(action="profile.updated", entity_id=user.pk).exists()


@pytest.mark.django_db
def test_choosing_another_name_at_first_sign_in(make_user, api_client):
    user = make_user("john.tan@example.com", display_name="")
    response = api_client(user).patch("/api/v1/me/", {"display_name": "JT"}, format="json")
    assert response.status_code == 200, response.json()
    user.refresh_from_db()
    assert (user.display_name, user.display_name_confirmed) == ("JT", True)


@pytest.mark.django_db
def test_a_blank_chosen_name_is_refused(make_user, api_client):
    user = make_user("john.tan@example.com", display_name="")
    response = api_client(user).patch("/api/v1/me/", {"display_name": "  "}, format="json")
    assert response.status_code == 400
    assert "display_name" in response.json()
    user.refresh_from_db()
    assert user.display_name_confirmed is False


@pytest.mark.django_db
def test_changing_only_the_theme_does_not_choose_the_name(make_user, api_client):
    user = make_user("john.tan@example.com", display_name="")
    api_client(user).patch("/api/v1/me/", {"theme": "dark"}, format="json")
    user.refresh_from_db()
    assert user.display_name_confirmed is False


@pytest.mark.django_db
def test_duplicate_invitation_is_rejected_case_insensitively(admin, make_user, api_client):
    make_user("taken@example.com")
    role = Role.objects.get(name="Viewer")
    response = api_client(admin).post(
        "/api/v1/users/", {"email": "TAKEN@example.com", "role": role.id}
    )
    assert response.status_code == 400
    assert "email" in response.json()


@pytest.mark.django_db
def test_changing_role_and_committees_is_audited(admin, make_user, api_client):
    user = make_user("m@example.com", committees=["WIC"])
    staff = Role.objects.get(name="OSC Staff")
    response = api_client(admin).patch(
        f"/api/v1/users/{user.id}/",
        {"role": staff.id, "committees": [Committee.objects.get(name="ITC").id]},
    )
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.role == staff
    entry = AuditEntry.objects.get(action="user.updated", entity_id=user.pk)
    assert set(entry.changes) == {"role", "committees"}


@pytest.mark.django_db
def test_email_of_a_signed_in_user_cannot_change(admin, make_user, api_client):
    user = make_user("m@example.com", microsoft_oid="oid-9")
    response = api_client(admin).patch(f"/api/v1/users/{user.id}/", {"email": "other@example.com"})
    assert response.status_code == 400


@pytest.mark.django_db
def test_cannot_deactivate_yourself_or_the_last_admin(admin, make_user, api_client):
    client = api_client(admin)
    assert client.patch(f"/api/v1/users/{admin.id}/", {"is_active": False}).status_code == 400

    second = make_user("admin2@example.com", role="Admin")
    manager = Role.objects.get(name="OSC Manager")
    # Demoting one of two admins is fine...
    assert client.patch(f"/api/v1/users/{second.id}/", {"role": manager.id}).status_code == 200
    # ...and a manager cannot touch the only remaining admin at all (it used to be refused as "at
    # least one administrator is required"; now the refusal comes first, see
    # test_privilege_escalation.py, and the last-admin check stays behind it as a second lock).
    boss = make_user("boss@example.com", role="OSC Manager")
    response = api_client(boss).patch(f"/api/v1/users/{admin.id}/", {"is_active": False})
    assert response.status_code == 403
    admin.refresh_from_db()
    assert admin.is_active


@pytest.mark.django_db
def test_delete_only_users_who_never_signed_in(admin, make_user, api_client):
    pending = make_user("pending@example.com")
    active = make_user("active@example.com", microsoft_oid="oid-1")
    client = api_client(admin)
    assert client.delete(f"/api/v1/users/{active.id}/").status_code == 409
    assert client.delete(f"/api/v1/users/{admin.id}/").status_code == 409
    assert client.delete(f"/api/v1/users/{pending.id}/").status_code == 204
    assert not User.objects.filter(pk=pending.pk).exists()
    assert AuditEntry.objects.filter(action="user.deleted", entity_id=pending.pk).exists()


# --- Roles -------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_roles_are_listable_by_user_managers_but_editable_only_by_role_managers(
    make_user, api_client
):
    manager = make_user("mgr@example.com", role="OSC Manager")  # users.manage, not roles.manage
    client = api_client(manager)
    assert client.get("/api/v1/roles/").status_code == 200
    assert client.post("/api/v1/roles/", {"name": "X", "permissions": []}).status_code == 403


@pytest.mark.django_db
def test_create_custom_role(admin, api_client):
    response = api_client(admin).post(
        "/api/v1/roles/",
        {
            "name": "Treasurer",
            "permissions": ["loans.view_all", "inventory.view", "inventory.view"],
        },
    )
    assert response.status_code == 201, response.json()
    assert response.json()["permissions"] == ["inventory.view", "loans.view_all"]
    assert response.json()["is_system"] is False


@pytest.mark.django_db
def test_unknown_permission_codes_are_rejected(admin, api_client):
    response = api_client(admin).post(
        "/api/v1/roles/", {"name": "Odd", "permissions": ["inventory.fly"]}
    )
    assert response.status_code == 400
    assert "inventory.fly" in str(response.json())


@pytest.mark.django_db
def test_system_roles_are_protected(admin, api_client):
    client = api_client(admin)
    admin_role = Role.objects.get(name="Admin")
    staff = Role.objects.get(name="OSC Staff")
    assert client.patch(f"/api/v1/roles/{staff.id}/", {"name": "Renamed"}).status_code == 400
    assert client.patch(f"/api/v1/roles/{admin_role.id}/", {"permissions": []}).status_code == 400
    assert client.delete(f"/api/v1/roles/{staff.id}/").status_code == 409
    # Built-in roles other than Admin may have their permissions tuned.
    response = client.patch(f"/api/v1/roles/{staff.id}/", {"permissions": ["inventory.view"]})
    assert response.status_code == 200


@pytest.mark.django_db
def test_role_in_use_cannot_be_deleted(admin, make_user, api_client):
    custom = Role.objects.create(name="Temp", permissions=["inventory.view"])
    make_user("u@example.com", role="Temp")
    client = api_client(admin)
    assert client.delete(f"/api/v1/roles/{custom.id}/").status_code == 409
    User.objects.filter(email="u@example.com").delete()
    assert client.delete(f"/api/v1/roles/{custom.id}/").status_code == 204


@pytest.mark.django_db
def test_permission_changes_take_effect_on_the_next_request(admin, make_user, api_client):
    role = Role.objects.create(name="Temp", permissions=["inventory.view"])
    user = make_user("u@example.com", role="Temp")
    assert api_client(user).get("/api/v1/audit/").status_code == 403
    api_client(admin).patch(f"/api/v1/roles/{role.id}/", {"permissions": ["audit.view"]})
    assert api_client(User.objects.get(pk=user.pk)).get("/api/v1/audit/").status_code == 200


@pytest.mark.django_db
def test_permission_catalogue_lists_every_code(admin, api_client):
    from apps.accounts.permissions import PERMISSION_CODES

    codes = {p["code"] for p in api_client(admin).get("/api/v1/permissions/").json()}
    assert codes == set(PERMISSION_CODES)


# --- Profile and appearance --------------------------------------------------------------------
@pytest.mark.django_db
def test_theme_defaults_to_following_the_device(make_user, api_client):
    user = make_user("m@example.com")
    assert user.theme == "system"
    assert api_client(user).get("/api/v1/me/").json()["theme"] == "system"


@pytest.mark.django_db
@pytest.mark.parametrize("theme", ["light", "dark", "system"])
def test_users_can_choose_their_theme(make_user, api_client, theme):
    user = make_user("m@example.com", theme="dark" if theme == "system" else "system")
    client = api_client(user)
    response = client.patch("/api/v1/me/", {"theme": theme})
    assert response.status_code == 200, response.json()
    assert response.json()["theme"] == theme
    user.refresh_from_db()
    assert user.theme == theme
    # The session payload the SPA reads on every page load agrees (a fresh load from the database).
    assert api_client(user).get("/api/auth/me").json()["theme"] == theme


@pytest.mark.django_db
def test_changing_the_theme_leaves_the_rest_of_the_profile_alone(make_user, api_client):
    user = make_user("m@example.com", display_name="Mo", phone="91234567", committees=["WIC"])
    assert api_client(user).patch("/api/v1/me/", {"theme": "dark"}).status_code == 200
    user.refresh_from_db()
    assert (user.display_name, user.phone, user.theme) == ("Mo", "91234567", "dark")
    assert [c.name for c in user.committees.all()] == ["WIC"]


@pytest.mark.django_db
def test_saving_the_name_without_a_theme_keeps_the_theme(make_user, api_client):
    user = make_user("m@example.com", theme="dark")
    response = api_client(user).put("/api/v1/me/", {"display_name": "New Name", "phone": ""})
    assert response.status_code == 200, response.json()
    user.refresh_from_db()
    assert (user.display_name, user.theme) == ("New Name", "dark")


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["purple", "Dark", "", None, 3, ["dark"]])
def test_unknown_themes_are_rejected(make_user, api_client, value):
    user = make_user("m@example.com", theme="light")
    response = api_client(user).patch("/api/v1/me/", {"theme": value}, format="json")
    assert response.status_code == 400
    assert "theme" in response.json()
    user.refresh_from_db()
    assert user.theme == "light"


@pytest.mark.django_db
def test_changing_your_theme_does_not_touch_anyone_elses(make_user, api_client):
    mine = make_user("mine@example.com")
    theirs = make_user("theirs@example.com", theme="light")
    other = make_user("other@example.com")
    api_client(mine).patch("/api/v1/me/", {"theme": "dark"})
    assert User.objects.get(pk=mine.pk).theme == "dark"
    assert User.objects.get(pk=theirs.pk).theme == "light"
    assert User.objects.get(pk=other.pk).theme == "system"


@pytest.mark.django_db
def test_administrators_cannot_set_another_persons_theme(admin, make_user, api_client):
    user = make_user("m@example.com")
    client = api_client(admin)
    response = client.patch(f"/api/v1/users/{user.id}/", {"theme": "dark"})
    assert response.status_code == 200
    assert "theme" not in response.json()
    user.refresh_from_db()
    assert user.theme == "system"


@pytest.mark.django_db
def test_the_profile_needs_a_signed_in_user(api_client):
    assert api_client().get("/api/v1/me/").status_code == 401
    assert api_client().patch("/api/v1/me/", {"theme": "dark"}).status_code == 401


@pytest.mark.django_db
def test_the_theme_cannot_be_set_on_creating_or_inviting_a_user(admin, api_client):
    role = Role.objects.get(name="Viewer")
    response = api_client(admin).post(
        "/api/v1/users/",
        {"email": "new@example.com", "display_name": "New", "role": role.id, "theme": "dark"},
    )
    assert response.status_code == 201, response.json()
    assert User.objects.get(email="new@example.com").theme == "system"


@pytest.mark.django_db
def test_theme_changes_are_not_audited_but_name_changes_are(make_user, api_client):
    user = make_user("m@example.com", display_name="Old Name")
    client = api_client(user)
    client.patch("/api/v1/me/", {"theme": "dark"})
    client.patch("/api/v1/me/", {"theme": "light", "display_name": "Old Name"})
    assert not AuditEntry.objects.filter(action="profile.updated").exists()

    client.patch("/api/v1/me/", {"display_name": "New Name", "theme": "dark"})
    entry = AuditEntry.objects.get(action="profile.updated", entity_id=user.pk)
    assert entry.changes == {"display_name": ["Old Name", "New Name"]}


# --- Telegram and the welcome step -------------------------------------------------------------
@pytest.mark.django_db
def test_people_can_give_their_telegram_handle(make_user, api_client):
    user = make_user("m@example.com")
    assert user.telegram == ""
    response = api_client(user).patch("/api/v1/me/", {"telegram": "@mo_example"}, format="json")
    assert response.status_code == 200, response.json()
    assert response.json()["telegram"] == "@mo_example"
    user.refresh_from_db()
    assert user.telegram == "@mo_example"
    # And it is part of who they are when the app loads.
    assert api_client(user).get("/api/auth/me").json()["telegram"] == "@mo_example"


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["mo_example", "@mo", "@mo example", "https://t.me/mo_example"])
def test_a_telegram_handle_must_look_like_one(make_user, api_client, value):
    user = make_user("m@example.com", telegram="@keep_this")
    response = api_client(user).patch("/api/v1/me/", {"telegram": value}, format="json")
    assert response.status_code == 400
    assert "@example" in response.json()["telegram"][0]
    user.refresh_from_db()
    assert user.telegram == "@keep_this"


@pytest.mark.django_db
def test_a_telegram_handle_can_be_removed_again(make_user, api_client):
    user = make_user("m@example.com", telegram="@mo_example")
    response = api_client(user).patch("/api/v1/me/", {"telegram": ""}, format="json")
    assert response.status_code == 200, response.json()
    user.refresh_from_db()
    assert user.telegram == ""


@pytest.mark.django_db
def test_telegram_changes_are_audited_with_the_name_and_phone(make_user, api_client):
    user = make_user("m@example.com", display_name="Mo")
    api_client(user).patch(
        "/api/v1/me/", {"telegram": "@mo_example", "phone": "9123"}, format="json"
    )
    entry = AuditEntry.objects.get(action="profile.updated", entity_id=user.pk)
    assert entry.changes == {"telegram": ["", "@mo_example"], "phone": ["", "9123"]}


@pytest.mark.django_db
def test_new_people_have_not_been_through_the_welcome_step(admin, api_client):
    role = Role.objects.get(name="Committee Member")
    response = api_client(admin).post(
        "/api/v1/users/", {"email": "new@example.com", "display_name": "New", "role": role.id}
    )
    assert response.status_code == 201, response.json()
    assert response.json()["profile_completed"] is False
    assert User.objects.get(email="new@example.com").profile_completed is False


@pytest.mark.django_db
def test_finishing_the_welcome_step_is_remembered(make_user, api_client):
    user = make_user("m@example.com", display_name="Mo")
    client = api_client(user)
    assert client.get("/api/auth/me").json()["profile_completed"] is False
    response = client.patch(
        "/api/v1/me/",
        {
            "display_name": "Mo",
            "phone": "9123",
            "telegram": "@mo_example",
            "profile_completed": True,
        },
        format="json",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["profile_completed"] is True
    user.refresh_from_db()
    assert (user.phone, user.telegram, user.profile_completed) == ("9123", "@mo_example", True)
    assert client.get("/api/auth/me").json()["profile_completed"] is True


@pytest.mark.django_db
def test_the_welcome_step_can_be_finished_with_nothing_filled_in(make_user, api_client):
    """Phone and Telegram are asked for, not demanded: someone without either is not locked out."""
    user = make_user("m@example.com", display_name="Mo")
    response = api_client(user).patch("/api/v1/me/", {"profile_completed": True}, format="json")
    assert response.status_code == 200, response.json()
    user.refresh_from_db()
    assert (user.phone, user.telegram, user.profile_completed) == ("", "", True)


@pytest.mark.django_db
def test_a_completed_profile_cannot_be_marked_incomplete(make_user, api_client):
    user = make_user("m@example.com", profile_completed=True)
    response = api_client(user).patch("/api/v1/me/", {"profile_completed": False}, format="json")
    assert response.status_code == 400
    assert "profile_completed" in response.json()
    user.refresh_from_db()
    assert user.profile_completed is True


@pytest.mark.django_db
def test_other_edits_leave_the_welcome_step_alone(make_user, api_client):
    user = make_user("m@example.com", display_name="Mo")
    api_client(user).patch("/api/v1/me/", {"theme": "dark", "phone": "9123"}, format="json")
    user.refresh_from_db()
    assert user.profile_completed is False


@pytest.mark.django_db
def test_administrators_can_see_and_edit_telegram_but_not_the_welcome_step(
    admin, make_user, api_client
):
    user = make_user("m@example.com", display_name="Mo")
    response = api_client(admin).patch(
        f"/api/v1/users/{user.pk}/",
        {"telegram": "@mo_example", "profile_completed": True},
        format="json",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["telegram"] == "@mo_example"
    assert response.json()["profile_completed"] is False
    user.refresh_from_db()
    assert (user.telegram, user.profile_completed) == ("@mo_example", False)
    entry = AuditEntry.objects.get(action="user.updated", entity_id=user.pk)
    assert entry.changes == {"telegram": ["", "@mo_example"]}


@pytest.mark.django_db
def test_an_invitation_can_carry_a_telegram_handle_and_refuses_a_bad_one(admin, api_client):
    role = Role.objects.get(name="Committee Member")
    client = api_client(admin)
    body = {"email": "new@example.com", "role": role.id, "phone": "9123"}
    refused = client.post("/api/v1/users/", {**body, "telegram": "new_person"}, format="json")
    assert refused.status_code == 400
    assert "telegram" in refused.json()
    assert not User.objects.filter(email="new@example.com").exists()

    created = client.post("/api/v1/users/", {**body, "telegram": "@new_person"}, format="json")
    assert created.status_code == 201, created.json()
    assert User.objects.get(email="new@example.com").telegram == "@new_person"


# --- Settings ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_settings_are_manager_only_but_public_bits_are_open(make_user, api_client):
    member = make_user("m@example.com")
    manager = make_user("mgr@example.com", role="OSC Manager")
    assert api_client(member).get("/api/v1/settings/").status_code == 403
    assert api_client(member).get("/api/v1/settings/public/").json()["loan_default_days"] == 7

    response = api_client(manager).patch("/api/v1/settings/", {"due_soon_days": 3})
    assert response.status_code == 200
    assert response.json()["due_soon_days"] == 3
    assert AuditEntry.objects.filter(action="settings.updated").exists()
