from datetime import timedelta

import pytest

from apps.accounts.models import Role, User
from apps.catalog.models import Committee, Location
from apps.core.models import SiteSettings
from apps.loans.models import Loan
from apps.storage.models import StorageEntry

DASHBOARD = "/api/v1/dashboard/"


@pytest.mark.django_db
def test_anonymous_users_are_turned_away(api_client):
    assert api_client().get(DASHBOARD).status_code == 401


@pytest.mark.django_db
def test_staff_see_the_whole_store_room(staff, api_client, make_loan, chair):
    make_loan("WIC", "requested")
    make_loan("ITC", "requested")
    make_loan("WIC", "out", qty=3)
    make_loan("ITC", "overdue", qty=2)

    body = api_client(staff).get(DASHBOARD).json()
    loans = body["loans"]
    assert (loans["waiting"], loans["out"], loans["overdue"]) == (2, 2, 1)
    assert loans["to_hand_over"] == 0
    assert [b["committee_name"] for b in loans["overdue_list"]] == ["ITC"]
    assert loans["overdue_list"][0]["days_overdue"] == 3
    assert [b["committee_name"] for b in loans["waiting_list"]] == ["WIC", "ITC"]  # oldest first
    assert body["inventory"]["item_count"] == 1
    assert body["storage"]["waiting"] == 0


@pytest.mark.django_db
def test_due_soon_counts_loans_inside_the_window(staff, api_client, make_loan, today):
    soon = make_loan("WIC", "out")
    later = make_loan("ITC", "out")
    Loan.objects.filter(pk=soon.pk).update(due_date=today + timedelta(days=2))
    Loan.objects.filter(pk=later.pk).update(due_date=today + timedelta(days=9))
    assert api_client(staff).get(DASHBOARD).json()["loans"]["due_soon"] == 1


@pytest.mark.django_db
def test_members_only_see_their_own_committee(member, api_client, make_loan):
    make_loan("WIC", "requested")
    make_loan("ITC", "requested")
    make_loan("ITC", "overdue")
    loans = api_client(member).get(DASHBOARD).json()["loans"]
    assert (loans["waiting"], loans["out"], loans["overdue"]) == (1, 0, 0)
    assert [b["committee_name"] for b in loans["waiting_list"]] == ["WIC"]


@pytest.mark.django_db
def test_sections_are_null_without_the_matching_permission(seeded, api_client):
    nobody = User.objects.create_user(
        "nobody@example.com", "Nobody", role=Role.objects.create(name="Nothing", permissions=[])
    )
    nobody.committees.set(Committee.objects.filter(name="WIC"))
    body = api_client(nobody).get(DASHBOARD).json()
    assert body == {"loans": None, "storage": None, "inventory": None}


@pytest.mark.django_db
def test_low_stock_uses_the_threshold_setting(staff, api_client, make_loan, chair):
    make_loan("WIC", "out", qty=9)  # 1 chair left in the room
    assert api_client(staff).get(DASHBOARD).json()["inventory"]["low_stock_count"] == 0
    site = SiteSettings.load()
    site.low_stock_threshold = 1
    site.save()
    inventory = api_client(staff).get(DASHBOARD).json()["inventory"]
    assert inventory["low_stock_count"] == 1
    assert inventory["low_stock"] == [
        {"id": chair.id, "name": "Chair", "location_name": "Athena", "in_room": 1}
    ]


@pytest.mark.django_db
def test_storage_summary_counts_stored_items_and_past_removal(staff, api_client, today):
    wic = Committee.objects.get(name="WIC").id
    athena = Location.objects.get(name="Athena").id

    def put_in(name, qty, remove_by):
        response = api_client(staff).post(
            "/api/v1/storage/entries/",
            {
                "committee": wic,
                "direction": "put_in",
                "name": name,
                "qty": qty,
                "location": athena,
                "contact_name": "Wendy",
                "remove_by": str(today + timedelta(days=5)),
                "record_now": True,
            },
        )
        assert response.status_code == 201, response.json()
        StorageEntry.objects.filter(pk=response.json()["id"]).update(remove_by=remove_by)

    put_in("Banner", 2, today - timedelta(days=1))  # past its removal date
    put_in("Lectern", 1, today + timedelta(days=9))
    storage = api_client(staff).get(DASHBOARD).json()["storage"]
    assert (storage["stored_items"], storage["stored_qty"], storage["past_removal"]) == (2, 3, 1)
