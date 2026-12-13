import pytest

from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Location


@pytest.mark.django_db
def test_everyone_signed_in_can_read_the_lists(make_user, api_client):
    member = make_user("m@example.com")
    for path in ("committees", "locations", "conditions"):
        response = api_client(member).get(f"/api/v1/{path}/")
        assert response.status_code == 200
        assert isinstance(response.json(), list)  # unpaginated pick-lists
    assert api_client().get("/api/v1/committees/").status_code == 401


@pytest.mark.django_db
def test_only_list_managers_can_edit(make_user, api_client):
    staff = make_user("s@example.com", role="OSC Staff")
    manager = make_user("mgr@example.com", role="OSC Manager")
    assert api_client(staff).post("/api/v1/locations/", {"name": "Foyer"}).status_code == 403
    response = api_client(manager).post("/api/v1/locations/", {"name": "Foyer"})
    assert response.status_code == 201
    assert AuditEntry.objects.filter(action="location.created").exists()


@pytest.mark.django_db
def test_names_are_unique_case_insensitively(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    response = api_client(manager).post("/api/v1/committees/", {"name": "wic"})
    assert response.status_code == 400


@pytest.mark.django_db
def test_only_one_default_owner(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    itc = Committee.objects.get(name="ITC")
    response = api_client(manager).patch(
        f"/api/v1/committees/{itc.id}/", {"is_default_owner": True}
    )
    assert response.status_code == 200
    assert list(Committee.objects.filter(is_default_owner=True)) == [itc]


@pytest.mark.django_db
def test_unused_entries_can_be_deleted(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    foyer = Location.objects.create(name="Foyer")
    assert api_client(manager).delete(f"/api/v1/locations/{foyer.id}/").status_code == 204
    assert AuditEntry.objects.filter(action="location.deleted", entity_id=foyer.id).exists()


@pytest.mark.django_db
def test_a_committee_has_a_full_name_and_a_division(make_user, api_client):
    member = make_user("m@example.com")
    rows = {row["name"]: row for row in api_client(member).get("/api/v1/committees/").json()}
    assert rows["OSC"]["full_name"] == "Operations Support Committee"
    assert rows["OSC"]["division"] == "secretariat"
    assert rows["STUDENTS UNION"]["division"] == ""


@pytest.mark.django_db
def test_committees_are_searched_by_full_name_and_filtered_by_division(make_user, api_client):
    member = make_user("m@example.com")
    found = api_client(member).get("/api/v1/committees/", {"search": "operations support"}).json()
    assert [row["name"] for row in found] == ["OSC"]
    secretariat = api_client(member).get("/api/v1/committees/", {"division": "secretariat"}).json()
    assert {row["name"] for row in secretariat} == {"HRC", "ITC", "OSC", "USO"}


@pytest.mark.django_db
def test_a_manager_sets_the_full_name_and_division_and_it_is_audited(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    created = api_client(manager).post(
        "/api/v1/committees/",
        {"name": "NEWCO", "full_name": "  New Committee  ", "division": "policy"},
    )
    assert created.status_code == 201
    assert created.json()["full_name"] == "New Committee"  # trimmed
    assert AuditEntry.objects.filter(action="committee.created").exists()
    changed = api_client(manager).patch(
        f"/api/v1/committees/{created.json()['id']}/", {"division": "finance"}
    )
    assert changed.status_code == 200
    assert AuditEntry.objects.filter(
        action="committee.updated", changes__has_key="division"
    ).exists()


@pytest.mark.django_db
def test_a_new_committee_needs_neither(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    response = api_client(manager).post("/api/v1/committees/", {"name": "NEWCO"})
    assert response.status_code == 201
    assert response.json()["full_name"] == "" and response.json()["division"] == ""


@pytest.mark.django_db
def test_an_unknown_division_is_refused(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    response = api_client(manager).post(
        "/api/v1/committees/", {"name": "NEWCO", "division": "operations"}
    )
    assert response.status_code == 400
    assert "division" in response.json()


@pytest.mark.django_db
def test_full_names_are_unique_case_insensitively_but_blank_ones_may_repeat(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    clash = api_client(manager).post(
        "/api/v1/committees/", {"name": "NEWCO", "full_name": "operations support committee"}
    )
    assert clash.status_code == 400 and "full_name" in clash.json()
    for name in ("ONE", "TWO"):
        assert api_client(manager).post("/api/v1/committees/", {"name": name}).status_code == 201
    osc = Committee.objects.get(name="OSC")
    same = api_client(manager).patch(
        f"/api/v1/committees/{osc.id}/", {"full_name": "Operations Support Committee"}
    )
    assert same.status_code == 200  # a committee does not clash with itself
