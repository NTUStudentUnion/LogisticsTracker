"""Inviting many people at once: `POST /api/v1/users/bulk/`.

The rule that matters: every row is checked like a single invitation, and the rows go in together or
not at all, so a file with one bad row can be corrected and sent again without anyone being invited
twice.
"""

import pytest

from apps.accounts.models import Role, User
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee
from apps.core.limits import MAX_BULK_USERS
from apps.notifications.models import EmailMessage

URL = "/api/v1/users/bulk/"


@pytest.fixture
def admin(make_user):
    return make_user("admin@example.com", role="Admin")


@pytest.fixture
def member_role(seeded):
    return Role.objects.get(name="Committee Member")


def row(email, role, **extra):
    return {"email": email, "role": role.id, **extra}


@pytest.mark.django_db
def test_everyone_in_the_list_is_invited(admin, member_role, api_client):
    wic = Committee.objects.get(name="WIC")
    response = api_client(admin).post(
        URL,
        {
            "users": [
                row(
                    "Ann.Lee@Example.com",
                    member_role,
                    display_name="Ann Lee",
                    phone="91234567",
                    telegram="@ann_lee",
                    committees=[wic.id],
                ),
                row("bob.tan@example.com", member_role),
            ]
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    body = response.json()["users"]
    assert [person["email"] for person in body] == ["ann.lee@example.com", "bob.tan@example.com"]
    assert all(person["invitation_pending"] for person in body)

    ann = User.objects.get(email="ann.lee@example.com")
    assert (ann.display_name, ann.phone, ann.telegram) == ("Ann Lee", "91234567", "@ann_lee")
    assert (ann.display_name_confirmed, ann.profile_completed) == (True, False)
    assert ann.invited_by == admin
    assert list(ann.committees.all()) == [wic]

    # Left without a name, the account is called by a guess and the person is asked at sign-in,
    # exactly as when one person is invited by email alone.
    bob = User.objects.get(email="bob.tan@example.com")
    assert (bob.display_name, bob.display_name_confirmed) == ("Bob Tan", False)
    assert bob.invited_by == admin


@pytest.mark.django_db
def test_each_person_is_audited_like_a_single_invitation(admin, member_role, api_client):
    api_client(admin).post(
        URL,
        {"users": [row("a@example.com", member_role), row("b@example.com", member_role)]},
        format="json",
    )
    created = AuditEntry.objects.filter(action="user.created")
    assert sorted(entry.summary for entry in created) == [
        "Created user a@example.com",
        "Created user b@example.com",
    ]
    assert created.first().actor == admin


@pytest.mark.django_db
def test_each_person_is_emailed_unless_the_sender_says_not_to(admin, member_role, api_client):
    client = api_client(admin)
    client.post(
        URL,
        {"users": [row("a@example.com", member_role), row("b@example.com", member_role)]},
        format="json",
    )
    invitations = EmailMessage.objects.filter(event="account.invited")
    assert sorted(invitations.values_list("to_email", flat=True)) == [
        "a@example.com",
        "b@example.com",
    ]

    client.post(
        URL,
        {"users": [row("c@example.com", member_role)], "send_invitations": False},
        format="json",
    )
    assert User.objects.filter(email="c@example.com").exists()
    assert not invitations.filter(to_email="c@example.com").exists()


@pytest.mark.django_db
def test_one_bad_row_adds_nobody_and_names_the_row(admin, make_user, member_role, api_client):
    make_user("taken@example.com")
    response = api_client(admin).post(
        URL,
        {
            "users": [
                row("fine@example.com", member_role),
                row("taken@example.com", member_role),
                row("also.fine@example.com", member_role, telegram="no_at_sign"),
            ]
        },
        format="json",
    )
    assert response.status_code == 400
    # Only the rows that are wrong are named, by their position in the list (the first is 0).
    errors = response.json()["users"]
    assert sorted(errors) == ["1", "2"]
    assert "already been registered" in errors["1"]["email"][0]
    assert "@example" in errors["2"]["telegram"][0]
    # Nobody was added, and nobody was told.
    assert not User.objects.filter(email__in=["fine@example.com", "also.fine@example.com"]).exists()
    assert not EmailMessage.objects.filter(event="account.invited").exists()
    assert not AuditEntry.objects.filter(action="user.created").exists()


@pytest.mark.django_db
def test_the_same_address_twice_in_one_list_is_refused(admin, member_role, api_client):
    response = api_client(admin).post(
        URL,
        {
            "users": [
                row("dup@example.com", member_role),
                row("other@example.com", member_role),
                row("DUP@example.com", member_role),
            ]
        },
        format="json",
    )
    assert response.status_code == 400
    errors = response.json()["users"]
    assert list(errors) == ["2"]
    assert "row 1" in errors["2"]["email"][0]
    assert not User.objects.filter(email__in=["dup@example.com", "other@example.com"]).exists()


@pytest.mark.django_db
def test_a_row_without_a_role_is_refused(admin, member_role, api_client):
    response = api_client(admin).post(
        URL,
        {"users": [row("a@example.com", member_role), {"email": "b@example.com"}]},
        format="json",
    )
    assert response.status_code == 400
    assert "role" in response.json()["users"]["1"]
    assert not User.objects.filter(email="a@example.com").exists()


@pytest.mark.django_db
def test_an_empty_list_is_refused(admin, api_client):
    response = api_client(admin).post(URL, {"users": []}, format="json")
    assert response.status_code == 400
    assert "empty" in response.json()["users"]["non_field_errors"][0]


@pytest.mark.django_db
def test_there_is_a_limit_to_how_many_at_once(admin, member_role, api_client):
    too_many = [row(f"person{n}@example.com", member_role) for n in range(MAX_BULK_USERS + 1)]
    response = api_client(admin).post(URL, {"users": too_many}, format="json")
    assert response.status_code == 400
    assert str(MAX_BULK_USERS) in response.json()["users"]["non_field_errors"][0]
    assert User.objects.count() == 1  # only the administrator

    exactly = too_many[:MAX_BULK_USERS]
    response = api_client(admin).post(
        URL, {"users": exactly, "send_invitations": False}, format="json"
    )
    assert response.status_code == 201, response.json()
    assert User.objects.count() == MAX_BULK_USERS + 1


@pytest.mark.django_db
def test_only_user_managers_can_add_people_in_bulk(make_user, member_role, api_client):
    body = {"users": [row("a@example.com", member_role)]}
    for who in (make_user("m@example.com"), make_user("s@example.com", role="OSC Staff")):
        assert api_client(who).post(URL, body, format="json").status_code == 403
    assert api_client().post(URL, body, format="json").status_code == 401
    assert not User.objects.filter(email="a@example.com").exists()


@pytest.mark.django_db
def test_a_manager_cannot_invite_a_whole_list_into_a_role_they_do_not_hold(
    make_user, member_role, api_client
):
    """The rule that stops `users.manage` becoming more access applies to every row."""
    manager = make_user("mgr@example.com", role="OSC Manager")
    admin_role = Role.objects.get(name="Admin")
    response = api_client(manager).post(
        URL,
        {"users": [row("a@example.com", member_role), row("b@example.com", admin_role)]},
        format="json",
    )
    assert response.status_code == 403
    assert not User.objects.filter(email__in=["a@example.com", "b@example.com"]).exists()


@pytest.mark.django_db
def test_the_welcome_step_and_the_theme_cannot_be_chosen_for_people(admin, member_role, api_client):
    response = api_client(admin).post(
        URL,
        {"users": [row("a@example.com", member_role, profile_completed=True, theme="dark")]},
        format="json",
    )
    assert response.status_code == 201, response.json()
    user = User.objects.get(email="a@example.com")
    assert (user.profile_completed, user.theme) == (False, "system")
