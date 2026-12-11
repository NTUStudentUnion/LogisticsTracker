"""The storage ledger end to end, through the HTTP API."""

from datetime import timedelta

import pytest

from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Location
from apps.notifications.models import EmailMessage
from apps.storage.models import StorageEntry

ENTRIES = "/api/v1/storage/entries/"
ITEMS = "/api/v1/storage/items/"


def request_entry(client, payload, **overrides):
    return client.post(ENTRIES, payload(**overrides))


def sent(event):
    return sorted(EmailMessage.objects.filter(event=event).values_list("to_email", flat=True))


def stored(client, query=""):
    return client.get(f"{ITEMS}{query}").json()


# --- Requesting ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_member_requests_a_put_in(member, staff, payload, api_client):
    response = request_entry(api_client(member), payload)
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["status"] == "requested"
    assert body["reference"] == f"ST-{body['id']:05d}"
    assert body["name"] == "Folding chair" and body["qty"] == 6
    assert body["actions"] == {
        "approve": False,
        "reject": False,
        "complete": False,
        "cancel": True,
        "edit": True,
    }
    assert sent("storage.requested") == ["staff@example.com"]
    assert sent("storage.request_received") == ["member@example.com", "wendy.contact@example.com"]
    assert AuditEntry.objects.filter(action="storage.requested").exists()


@pytest.mark.django_db
def test_members_cannot_request_for_other_committees_but_staff_can(
    member, staff, payload, api_client
):
    itc = Committee.objects.get(name="ITC").id
    assert request_entry(api_client(member), payload, committee=itc).status_code == 403
    assert request_entry(api_client(staff), payload, committee=itc).status_code == 201


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"qty": 0}, "greater than or equal to 1"),
        ({"name": "   "}, "may not be blank"),
        ({"remove_by": "2000-01-01"}, "cannot be in the past"),
        ({"direction": "sideways"}, "not a valid choice"),
    ],
)
def test_request_validation(member, payload, api_client, overrides, fragment):
    response = request_entry(api_client(member), payload, **overrides)
    assert response.status_code == 400
    assert fragment in str(response.json())


@pytest.mark.django_db
def test_only_put_ins_have_a_removal_date(member, staff, payload, api_client, put_in):
    put_in(qty=6)
    response = request_entry(api_client(member), payload, direction="took_out", qty=2)
    assert response.status_code == 400 and "removal date" in str(response.json())


# --- Stock only changes when an entry is completed -----------------------------------------------
@pytest.mark.django_db
def test_stock_changes_only_on_completion(member, staff, payload, api_client, today):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    client = api_client(staff)
    assert stored(client) == []

    approved = client.post(f"{ENTRIES}{entry_id}/approve/", {"note": "Bring it on Monday"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert stored(client) == []  # approved is a promise, not stock
    assert (
        "Bring it on Monday"
        in EmailMessage.objects.get(
            event="storage.approved", to_email="member@example.com"
        ).body_text
    )

    done = client.post(f"{ENTRIES}{entry_id}/complete/", {})
    assert done.status_code == 200, done.json()
    assert done.json()["status"] == "completed" and done.json()["date"] == str(today)
    (row,) = stored(client)
    assert (row["committee_name"], row["name"], row["stored_qty"]) == ("WIC", "Folding chair", 6)
    assert row["location_name"] == "Athena" and row["last_put_in"] == str(today)
    assert sent("storage.completed") == ["member@example.com", "wendy.contact@example.com"]
    assert (
        "Folding chair x 6"
        in EmailMessage.objects.filter(event="storage.completed").first().subject
    )


@pytest.mark.django_db
def test_completing_straight_from_requested_implies_the_decision(
    member, staff, payload, api_client
):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    done = api_client(staff).post(f"{ENTRIES}{entry_id}/complete/", {})
    assert done.status_code == 200
    entry = StorageEntry.objects.get(pk=entry_id)
    assert entry.decided_by == entry.completed_by == staff


@pytest.mark.django_db
def test_completion_date_cannot_be_in_the_future(member, staff, payload, api_client, today):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    future = str(today + timedelta(days=1))
    response = api_client(staff).post(f"{ENTRIES}{entry_id}/complete/", {"date": future})
    assert response.status_code == 400


@pytest.mark.django_db
def test_walk_in_is_recorded_as_done_without_request_emails(
    member, staff, payload, api_client, put_in
):
    body = put_in(qty=4)
    assert body["status"] == "completed"
    assert sent("storage.requested") == []
    assert sent("storage.completed") == ["wendy.contact@example.com"]  # staff are not the owner
    assert request_entry(api_client(member), payload, record_now=True).status_code == 403


@pytest.mark.django_db
def test_name_spelling_is_kept_consistent(staff, api_client, put_in):
    put_in(qty=2, name="Folding chair")
    put_in(qty=3, name="  folding   CHAIR ")
    (row,) = stored(api_client(staff))
    assert (row["name"], row["stored_qty"]) == ("Folding chair", 5)


@pytest.mark.django_db
def test_same_name_at_another_location_is_a_separate_item(staff, api_client, put_in, seeded):
    put_in(qty=2)
    put_in(qty=3, location=Location.objects.get(name="SU Store Room").id)
    rows = stored(api_client(staff))
    assert sorted(r["stored_qty"] for r in rows) == [2, 3]


# --- Take-outs -----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_take_out_reduces_stock_and_cannot_exceed_it(member, staff, payload, api_client, put_in):
    put_in(qty=6)
    too_many = request_entry(
        api_client(member), payload, direction="took_out", qty=7, remove_by=None
    )
    assert too_many.status_code == 409
    assert too_many.json()["code"] == "insufficient_stored"
    assert "6 Folding chair stored at Athena" in too_many.json()["detail"]

    ok = request_entry(api_client(member), payload, direction="took_out", qty=4, remove_by=None)
    assert ok.status_code == 201, ok.json()
    api_client(staff).post(f"{ENTRIES}{ok.json()['id']}/complete/", {})
    assert [r["stored_qty"] for r in stored(api_client(staff))] == [2]


@pytest.mark.django_db
def test_stock_is_rechecked_when_completing(member, staff, payload, api_client, put_in):
    put_in(qty=4)
    ids = [
        request_entry(
            api_client(member), payload, direction="took_out", qty=3, remove_by=None
        ).json()["id"]
        for _ in range(2)
    ]
    client = api_client(staff)
    assert client.post(f"{ENTRIES}{ids[0]}/complete/", {}).status_code == 200
    blocked = client.post(f"{ENTRIES}{ids[1]}/complete/", {})
    assert blocked.status_code == 409 and blocked.json()["code"] == "insufficient_stored"
    assert StorageEntry.objects.get(pk=ids[1]).status == "requested"  # nothing half-done
    assert [r["stored_qty"] for r in stored(client)] == [1]


@pytest.mark.django_db
def test_taking_everything_out_removes_the_row(member, staff, payload, api_client, put_in):
    put_in(qty=2)
    out = request_entry(api_client(member), payload, direction="took_out", qty=2, remove_by=None)
    api_client(staff).post(f"{ENTRIES}{out.json()['id']}/complete/", {})
    assert stored(api_client(staff)) == []


@pytest.mark.django_db
def test_cannot_take_out_what_another_committee_stored(member, staff, payload, api_client, put_in):
    put_in(qty=5, committee=Committee.objects.get(name="ITC").id)
    response = request_entry(
        api_client(member), payload, direction="took_out", qty=1, remove_by=None
    )
    assert response.status_code == 409  # WIC has nothing stored, whatever ITC has


# --- Rejecting and cancelling --------------------------------------------------------------------
@pytest.mark.django_db
def test_rejection_needs_a_reason_and_tells_the_committee(member, staff, payload, api_client):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    client = api_client(staff)
    assert client.post(f"{ENTRIES}{entry_id}/reject/", {"note": " "}).status_code == 400
    response = client.post(f"{ENTRIES}{entry_id}/reject/", {"note": "Store room is full"})
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    assert (
        "Store room is full"
        in EmailMessage.objects.get(
            event="storage.rejected", to_email="member@example.com"
        ).body_text
    )
    assert client.post(f"{ENTRIES}{entry_id}/approve/").status_code == 409


@pytest.mark.django_db
def test_requester_cancel_alerts_ops_and_staff_cancel_alerts_the_committee(
    member, staff, payload, api_client
):
    first = request_entry(api_client(member), payload).json()["id"]
    second = request_entry(api_client(member), payload).json()["id"]
    assert api_client(member).post(f"{ENTRIES}{first}/cancel/").json()["status"] == "cancelled"
    assert sent("storage.cancelled_by_requester") == ["staff@example.com"]
    api_client(staff).post(f"{ENTRIES}{second}/cancel/", {"note": "Duplicate"})
    assert "member@example.com" in sent("storage.cancelled")


@pytest.mark.django_db
def test_completed_entries_cannot_be_cancelled(member, staff, payload, api_client, put_in):
    entry = put_in(qty=3)
    assert api_client(staff).post(f"{ENTRIES}{entry['id']}/cancel/").status_code == 409


@pytest.mark.django_db
def test_members_cannot_decide(member, payload, api_client):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    for action in ("approve", "reject", "complete"):
        assert api_client(member).post(f"{ENTRIES}{entry_id}/{action}/", {}).status_code == 403


# --- Editing -------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_requester_edits_while_waiting_but_not_after_approval(
    member, staff, payload, api_client, today
):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    url = f"{ENTRIES}{entry_id}/"
    response = api_client(member).patch(url, {"qty": 9, "remarks": "Updated"})
    assert response.status_code == 200, response.json()
    assert (response.json()["qty"], response.json()["remarks"]) == (9, "Updated")
    api_client(staff).post(f"{url}approve/")
    assert api_client(member).patch(url, {"qty": 1}).status_code == 409
    assert api_client(staff).patch(url, {"qty": 8}).status_code == 200


@pytest.mark.django_db
def test_staff_can_move_the_removal_date_of_a_completed_put_in_but_not_its_quantity(
    staff, api_client, put_in, today
):
    entry = put_in(qty=3)
    url = f"{ENTRIES}{entry['id']}/"
    later = str(today + timedelta(days=60))
    assert api_client(staff).patch(url, {"remove_by": later}).json()["remove_by"] == later
    assert api_client(staff).patch(url, {"qty": 99}).status_code == 400
    assert AuditEntry.objects.get(action="storage.updated").changes["remove_by"][1] == later


# --- Visibility ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_scoping_and_filters(member, staff, payload, api_client, make_user, put_in):
    itc = Committee.objects.get(name="ITC")
    other = make_user("other@example.com", committees=["ITC"])
    viewer = make_user("v@example.com", role="Viewer")
    mine = request_entry(api_client(member), payload).json()["id"]
    theirs = request_entry(api_client(other), payload, committee=itc.id).json()["id"]
    put_in(qty=2)
    put_in(qty=5, committee=itc.id)

    def ids(client, query=""):
        return {row["id"] for row in client.get(f"{ENTRIES}{query}").json()["results"]}

    assert mine in ids(api_client(member)) and theirs not in ids(api_client(member))
    assert {mine, theirs} <= ids(api_client(staff)) and {mine, theirs} <= ids(api_client(viewer))
    assert ids(api_client(staff), f"?committee={itc.id}") >= {theirs}
    assert mine not in ids(api_client(staff), f"?committee={itc.id}")
    assert {mine, theirs} <= ids(api_client(staff), "?status=requested&open=true")
    assert api_client(other).get(f"{ENTRIES}{mine}/").status_code == 404
    assert api_client(other).post(f"{ENTRIES}{mine}/cancel/").status_code == 404

    # The stored-items list is scoped the same way.
    assert [r["committee_name"] for r in stored(api_client(member))] == ["WIC"]
    assert sorted(r["committee_name"] for r in stored(api_client(staff))) == ["ITC", "WIC"]
    assert [
        r["committee_name"] for r in stored(api_client(staff), f"?search=chair&committee={itc.id}")
    ] == ["ITC"]
    assert stored(api_client(staff), "?search=lectern") == []


@pytest.mark.django_db
def test_entries_cannot_be_deleted_or_replaced(member, staff, payload, api_client):
    entry_id = request_entry(api_client(member), payload).json()["id"]
    assert api_client(staff).delete(f"{ENTRIES}{entry_id}/").status_code == 403
    assert api_client(staff).put(f"{ENTRIES}{entry_id}/", {}).status_code == 403
    assert StorageEntry.objects.filter(pk=entry_id).exists()


@pytest.mark.django_db
def test_anonymous_users_are_turned_away(api_client):
    assert api_client().get(ENTRIES).status_code == 401
    assert api_client().get(ITEMS).status_code == 401
