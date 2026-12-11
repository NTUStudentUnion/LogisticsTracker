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
