import pytest

from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Location
from apps.inventory.models import Item


@pytest.fixture
def item(seeded):
    return Item.objects.create(
        name="Stanchion",
        owner=Committee.objects.get(is_default_owner=True),
        location=Location.objects.get(name="SU Store Room"),
        owned_qty=20,
    )


@pytest.mark.django_db
def test_members_can_read_but_not_edit(item, make_user, api_client):
    member = make_user("m@example.com")
    client = api_client(member)
    assert client.get("/api/v1/items/").json()["count"] == 1
    assert client.patch(f"/api/v1/items/{item.id}/", {"owned_qty": 5}).status_code == 403
    assert client.post("/api/v1/items/", {}).status_code == 403


@pytest.mark.django_db
def test_staff_can_add_an_item(make_user, api_client):
    staff = make_user("s@example.com", role="OSC Staff")
    payload = {
        "name": "Trolley",
        "owner": Committee.objects.get(is_default_owner=True).id,
        "location": Location.objects.get(name="SU Room").id,
        "owned_qty": 2,
    }
    response = api_client(staff).post("/api/v1/items/", payload)
    assert response.status_code == 201, response.json()
    assert response.json()["owner_name"] == "STUDENTS UNION"
    assert AuditEntry.objects.filter(action="item.created").exists()


@pytest.mark.django_db
def test_same_item_twice_at_one_location_is_rejected_but_fine_elsewhere(
    item, make_user, api_client
):
    staff = make_user("s@example.com", role="OSC Staff")
    client = api_client(staff)
    base = {"name": "stanchion", "owner": item.owner_id, "owned_qty": 3}
    same_place = client.post("/api/v1/items/", {**base, "location": item.location_id})
    assert same_place.status_code == 400
    elsewhere = client.post(
        "/api/v1/items/", {**base, "location": Location.objects.get(name="Athena").id}
    )
    assert elsewhere.status_code == 201


@pytest.mark.django_db
def test_damaged_cannot_exceed_owned(item, make_user, api_client):
    staff = make_user("s@example.com", role="OSC Staff")
    response = api_client(staff).patch(f"/api/v1/items/{item.id}/", {"damaged_qty": 21})
    assert response.status_code == 400
    assert "damaged_qty" in response.json()


@pytest.mark.django_db
def test_quantity_changes_are_audited(item, make_user, api_client):
    staff = make_user("s@example.com", role="OSC Staff")
    api_client(staff).patch(f"/api/v1/items/{item.id}/", {"owned_qty": 18, "damaged_qty": 2})
    entry = AuditEntry.objects.get(action="item.updated", entity_id=item.id)
    assert entry.changes == {"owned_qty": [20, 18], "damaged_qty": [0, 2]}


@pytest.mark.django_db
def test_search_and_filter(item, make_user, api_client):
    other = Item.objects.create(
        name="Foldable table",
        owner=item.owner,
        location=Location.objects.get(name="Athena"),
        owned_qty=15,
    )
    client = api_client(make_user("m@example.com"))
    assert [i["id"] for i in client.get("/api/v1/items/?search=table").json()["results"]] == [
        other.id
    ]
    athena = Location.objects.get(name="Athena").id
    assert client.get(f"/api/v1/items/?location={athena}").json()["count"] == 1
