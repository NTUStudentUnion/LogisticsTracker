"""The loan lifecycle end to end, through the HTTP API."""

from datetime import timedelta

import pytest

from apps.audit.models import AuditEntry
from apps.inventory.models import Item
from apps.loans.models import Loan, LoanStatus
from apps.notifications.models import EmailMessage


def create(client, payload, *lines, **overrides):
    return client.post("/api/v1/loans/", payload(*lines, **overrides))


def emails(event):
    return list(EmailMessage.objects.filter(event=event).values_list("to_email", flat=True))


# --- Requesting ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_member_requests_a_loan(member, staff, stool, payload, api_client, stock):
    response = create(api_client(member), payload, (stool, 4))
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["status"] == "requested"
    assert body["reference"] == f"LN-{body['id']:05d}"
    assert body["lines"][0]["qty"] == 4 and body["lines"][0]["item_name"] == "Stool"
    assert body["actions"] == {
        "approve": False,
        "reject": False,
        "issue": False,
        "record_return": False,
        "cancel": True,
        "edit": True,
    }
    s = stock(stool)
    assert (s.on_loan, s.reserved, s.in_room, s.available) == (0, 0, 9, 9)  # nothing promised yet
    # OSC is told; the borrower gets an acknowledgement (to the account and the contact email).
    assert emails("loan.requested") == ["staff@example.com"]
    assert sorted(emails("loan.request_received")) == [
        "member@example.com",
        "wendy.contact@example.com",
    ]
    assert AuditEntry.objects.filter(action="loan.requested").exists()


@pytest.mark.django_db
def test_members_cannot_request_for_other_committees_but_staff_can(
    member, staff, stool, payload, api_client
):
    from apps.catalog.models import Committee

    itc = Committee.objects.get(name="ITC").id
    assert create(api_client(member), payload, (stool, 1), committee=itc).status_code == 403
    assert create(api_client(staff), payload, (stool, 1), committee=itc).status_code == 201


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "lines", "fragment"),
    [
        ({"due_date": "2000-01-01"}, [("stool", 1)], "before the collection date"),
        ({"needed_from": "2000-01-01", "due_date": "2000-01-02"}, [("stool", 1)], "in the past"),
        ({}, [], "at least one item"),
        ({}, [("stool", 1), ("stool", 2)], "listed twice"),
        ({}, [("stool", 10)], "only have 9 usable"),
    ],
)
def test_request_validation(member, stool, payload, api_client, overrides, lines, fragment):
    items = {"stool": stool}
    response = create(api_client(member), payload, *[(items[k], q) for k, q in lines], **overrides)
    assert response.status_code == 400
    assert fragment in str(response.json())


@pytest.mark.django_db
def test_retired_items_cannot_be_requested(member, stool, payload, api_client):
    Item.objects.filter(pk=stool.pk).update(is_active=False)
    response = create(api_client(member), payload, (stool, 1))
    assert response.status_code == 400 and "no longer available" in str(response.json())


# --- Approving and reserving -------------------------------------------------------------------
@pytest.mark.django_db
def test_approval_reserves_stock_and_emails_the_borrower(
    member, staff, stool, payload, api_client, stock
):
    loan_id = create(api_client(member), payload, (stool, 4)).json()["id"]
    response = api_client(staff).post(f"/api/v1/loans/{loan_id}/approve/", {"note": "Bring ID"})
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "approved"
    s = stock(stool)
    assert (s.on_loan, s.reserved, s.in_room, s.available) == (0, 4, 9, 5)
    approved = EmailMessage.objects.filter(event="loan.approved")
    assert sorted(approved.values_list("to_email", flat=True)) == [
        "member@example.com",
        "wendy.contact@example.com",
    ]
    assert "Bring ID" in approved.first().body_text


@pytest.mark.django_db
def test_cannot_promise_more_than_is_available(
    member, staff, stool, payload, api_client, make_user
):
    other = make_user("other@example.com", committees=["ITC"])
    first = create(api_client(member), payload, (stool, 6)).json()["id"]
    second = create(
        api_client(other), payload, (stool, 6), committee=other.committees.first().id
    ).json()["id"]
    assert api_client(staff).post(f"/api/v1/loans/{first}/approve/").status_code == 200
    response = api_client(staff).post(f"/api/v1/loans/{second}/approve/")
    assert response.status_code == 409
    assert response.json()["code"] == "insufficient_stock"
    assert "3 available, 6 requested" in response.json()["detail"]
    assert Loan.objects.get(pk=second).status == LoanStatus.REQUESTED  # nothing half-done


@pytest.mark.django_db
def test_approver_can_reduce_the_quantity(member, staff, stool, payload, api_client, stock):
    created = create(api_client(member), payload, (stool, 8)).json()
    line = created["lines"][0]["id"]
    response = api_client(staff).post(
        f"/api/v1/loans/{created['id']}/approve/", {"lines": [{"line": line, "qty": 3}]}
    )
    assert response.status_code == 200
    assert response.json()["lines"][0]["qty"] == 3
    assert stock(stool).reserved == 3


@pytest.mark.django_db
def test_members_cannot_decide(member, stool, payload, api_client):
    loan_id = create(api_client(member), payload, (stool, 1)).json()["id"]
    for action in ("approve", "reject", "issue", "returns"):
        assert api_client(member).post(f"/api/v1/loans/{loan_id}/{action}/", {}).status_code == 403


@pytest.mark.django_db
def test_rejection_needs_a_reason_and_tells_the_borrower(member, staff, stool, payload, api_client):
    loan_id = create(api_client(member), payload, (stool, 1)).json()["id"]
    client = api_client(staff)
    assert client.post(f"/api/v1/loans/{loan_id}/reject/", {"note": "  "}).status_code == 400
    response = client.post(f"/api/v1/loans/{loan_id}/reject/", {"note": "Booked out that week"})
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    assert (
        "Booked out that week"
        in EmailMessage.objects.get(event="loan.rejected", to_email="member@example.com").body_text
    )
    assert client.post(f"/api/v1/loans/{loan_id}/approve/").status_code == 409  # already decided


# --- Cancelling ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_cancelling_an_approved_loan_releases_the_reservation(
    member, staff, stool, payload, api_client, stock
):
    loan_id = create(api_client(member), payload, (stool, 4)).json()["id"]
    api_client(staff).post(f"/api/v1/loans/{loan_id}/approve/")
    assert stock(stool).reserved == 4
    response = api_client(member).post(f"/api/v1/loans/{loan_id}/cancel/")
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    assert stock(stool).reserved == 0
    assert emails("loan.cancelled_by_requester") == ["staff@example.com"]


@pytest.mark.django_db
def test_staff_cancelling_tells_the_borrower(member, staff, stool, payload, api_client):
    loan_id = create(api_client(member), payload, (stool, 1)).json()["id"]
    api_client(staff).post(f"/api/v1/loans/{loan_id}/cancel/", {"note": "Event cancelled"})
    assert "member@example.com" in emails("loan.cancelled")


@pytest.mark.django_db
def test_other_committees_cannot_see_or_cancel_my_loan(
    member, stool, payload, api_client, make_user
):
    loan_id = create(api_client(member), payload, (stool, 1)).json()["id"]
    outsider = make_user("out@example.com", committees=["ITC"])
    assert api_client(outsider).get(f"/api/v1/loans/{loan_id}/").status_code == 404
    assert api_client(outsider).post(f"/api/v1/loans/{loan_id}/cancel/").status_code == 404


# --- Handing over and returning ------------------------------------------------------------------
@pytest.mark.django_db
def test_hand_over_then_partial_then_final_return(
    member, staff, stool, payload, api_client, stock, condition, today
):
    loan_id = create(api_client(member), payload, (stool, 5)).json()["id"]
    client = api_client(staff)
    client.post(f"/api/v1/loans/{loan_id}/approve/")

    issued = client.post(f"/api/v1/loans/{loan_id}/issue/", {})
    assert issued.status_code == 200 and issued.json()["status"] == "on_loan"
    assert issued.json()["date_out"] == str(today)
    s = stock(stool)
    assert (s.on_loan, s.reserved, s.in_room, s.available) == (5, 0, 4, 4)
    assert "member@example.com" in emails("loan.issued")

    line = issued.json()["lines"][0]["id"]
    good = condition("Good").id
    first = client.post(
        f"/api/v1/loans/{loan_id}/returns/",
        {"returns": [{"line": line, "qty": 2, "condition": good}]},
    )
    assert first.status_code == 200 and first.json()["status"] == "partly_returned"
    assert first.json()["lines"][0]["outstanding"] == 3
    assert stock(stool).on_loan == 3
    assert "member@example.com" in emails("loan.partly_returned")

    final = client.post(
        f"/api/v1/loans/{loan_id}/returns/",
        {"returns": [{"line": line, "qty": 3, "condition": good, "remarks": "all clean"}]},
    )
    assert final.json()["status"] == "returned" and final.json()["returned_at"]
    assert len(final.json()["returns"]) == 2  # two batches, no fixed "three slots"
    assert stock(stool).on_loan == 0 and stock(stool).in_room == 9
    assert "member@example.com" in emails("loan.returned")
    assert (
        client.post(
            f"/api/v1/loans/{loan_id}/returns/",
            {"returns": [{"line": line, "qty": 1, "condition": good}]},
        ).status_code
        == 409
    )


@pytest.mark.django_db
def test_returns_cannot_exceed_what_is_out(member, staff, stool, payload, api_client, condition):
    loan_id = create(api_client(member), payload, (stool, 3)).json()["id"]
    client = api_client(staff)
    issued = client.post(f"/api/v1/loans/{loan_id}/issue/", {}).json()
    line = issued["lines"][0]["id"]
    response = client.post(
        f"/api/v1/loans/{loan_id}/returns/",
        {
            "returns": [
                {"line": line, "qty": 2, "condition": condition("Good").id},
                {"line": line, "qty": 2, "condition": condition("Good").id},
            ]
        },
    )
    # The first 2 fit; the second 2 do not, because only 1 is still out after the first.
    assert response.status_code == 400 and "Only 1 Stool are still out" in str(response.json())
    assert Loan.objects.get(pk=loan_id).lines.first().returned_qty == 0  # whole batch rolled back


@pytest.mark.django_db
def test_several_entries_for_one_line_in_one_request(
    member, staff, stool, payload, api_client, condition
):
    loan_id = create(api_client(member), payload, (stool, 3)).json()["id"]
    client = api_client(staff)
    line = client.post(f"/api/v1/loans/{loan_id}/issue/", {}).json()["lines"][0]["id"]
    good = condition("Good").id
    response = client.post(
        f"/api/v1/loans/{loan_id}/returns/",
        {
            "returns": [
                {"line": line, "qty": 2, "condition": good},
                {"line": line, "qty": 1, "condition": good},
            ]
        },
    )
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "returned"
    assert [r["qty"] for r in response.json()["returns"]] == [2, 1]


@pytest.mark.django_db
def test_damaged_return_moves_stock_to_damaged_and_alerts_ops(
    member, staff, stool, payload, api_client, stock, condition
):
    loan_id = create(api_client(member), payload, (stool, 3)).json()["id"]
    client = api_client(staff)
    line = client.post(f"/api/v1/loans/{loan_id}/issue/", {}).json()["lines"][0]["id"]
    in_room_while_out = stock(stool).in_room
    client.post(
        f"/api/v1/loans/{loan_id}/returns/",
        {"returns": [{"line": line, "qty": 3, "condition": condition("Damaged").id}]},
    )
    stool.refresh_from_db()
    assert stool.damaged_qty == 1 + 3 and stool.owned_qty == 10
    assert stock(stool).in_room == in_room_while_out  # damaged ones never become usable
    assert emails("loan.return_problem") == ["staff@example.com"]
    assert AuditEntry.objects.filter(action="item.updated", entity_id=stool.id).exists()


@pytest.mark.django_db
def test_lost_return_writes_the_items_off(
    member, staff, stool, payload, api_client, stock, condition
):
    loan_id = create(api_client(member), payload, (stool, 2)).json()["id"]
    client = api_client(staff)
    line = client.post(f"/api/v1/loans/{loan_id}/issue/", {}).json()["lines"][0]["id"]
    client.post(
        f"/api/v1/loans/{loan_id}/returns/",
        {"returns": [{"line": line, "qty": 2, "condition": condition("Lost").id}]},
    )
    stool.refresh_from_db()
    assert stool.owned_qty == 8
    s = stock(stool)
    assert (s.on_loan, s.in_room) == (0, 7)


@pytest.mark.django_db
def test_issue_checks_stock_and_dates(member, staff, stool, payload, api_client, today):
    loan_id = create(api_client(member), payload, (stool, 9)).json()["id"]
    other = create(api_client(staff), payload, (stool, 9)).json()["id"]
    client = api_client(staff)
    assert (
        client.post(
            f"/api/v1/loans/{loan_id}/issue/", {"date_out": str(today + timedelta(days=2))}
        ).status_code
        == 400
    )
    assert client.post(f"/api/v1/loans/{loan_id}/issue/", {}).status_code == 200
    blocked = client.post(f"/api/v1/loans/{other}/issue/", {})
    assert blocked.status_code == 409 and blocked.json()["code"] == "insufficient_stock"


@pytest.mark.django_db
def test_issuing_an_approved_loan_ignores_its_own_reservation(
    member, staff, stool, payload, api_client
):
    loan_id = create(api_client(member), payload, (stool, 9)).json()["id"]
    client = api_client(staff)
    assert client.post(f"/api/v1/loans/{loan_id}/approve/").status_code == 200
    assert client.post(f"/api/v1/loans/{loan_id}/issue/", {}).status_code == 200


@pytest.mark.django_db
def test_staff_can_record_a_loan_handed_over_on_the_spot(
    member, staff, stool, payload, api_client, today
):
    response = create(
        api_client(staff),
        payload,
        (stool, 2),
        issue_now=True,
        needed_from=str(today),
        date_out=str(today),
    )
    assert response.status_code == 201, response.json()
    assert response.json()["status"] == "on_loan"
    assert emails("loan.requested") == []  # no request/approval chatter for a walk-up loan
    assert "wendy.contact@example.com" in emails("loan.issued")
    assert create(api_client(member), payload, (stool, 1), issue_now=True).status_code == 403


@pytest.mark.django_db
def test_low_stock_alert_goes_to_ops_once_a_day(member, staff, stool, table, payload, api_client):
    client = api_client(staff)
    for _ in range(2):
        loan = create(client, payload, (table, 2), issue_now=True)
        assert loan.status_code == 201
    assert emails("stock.low") == [
        "staff@example.com"
    ]  # table hit 0 on the 2nd loan; deduped per day


# --- Editing -------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_requester_can_edit_while_pending_but_not_once_approved(
    member, staff, stool, payload, api_client, today
):
    created = create(api_client(member), payload, (stool, 2)).json()
    url = f"/api/v1/loans/{created['id']}/"
    response = api_client(member).patch(
        url, {"purpose": "Updated", "lines": [{"item": stool.id, "qty": 5}]}
    )
    assert response.status_code == 200, response.json()
    assert response.json()["purpose"] == "Updated" and response.json()["lines"][0]["qty"] == 5

    api_client(staff).post(f"{url}approve/")
    assert api_client(member).patch(url, {"purpose": "Too late"}).status_code == 409
    assert api_client(staff).patch(url, {"purpose": "Staff can"}).status_code == 200


@pytest.mark.django_db
def test_extending_a_loan_that_is_out_but_not_its_items(
    member, staff, stool, payload, api_client, today
):
    created = create(api_client(member), payload, (stool, 2)).json()
    url = f"/api/v1/loans/{created['id']}/"
    api_client(staff).post(f"{url}issue/", {})
    new_due = str(today + timedelta(days=14))
    extended = api_client(staff).patch(url, {"due_date": new_due})
    assert extended.status_code == 200 and extended.json()["due_date"] == new_due
    assert AuditEntry.objects.get(action="loan.updated").changes["due_date"][1] == new_due
    assert (
        api_client(staff).patch(url, {"lines": [{"item": stool.id, "qty": 1}]}).status_code == 409
    )
    assert api_client(member).patch(url, {"due_date": new_due}).status_code == 409


# --- Visibility ----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_scoping_and_filters(member, staff, stool, payload, api_client, make_user, today):
    from apps.catalog.models import Committee

    other = make_user("other@example.com", committees=["ITC"])
    viewer = make_user("v@example.com", role="Viewer")
    mine = create(api_client(member), payload, (stool, 1)).json()["id"]
    theirs = create(
        api_client(other), payload, (stool, 1), committee=Committee.objects.get(name="ITC").id
    ).json()["id"]

    def ids(client, query=""):
        return {row["id"] for row in client.get(f"/api/v1/loans/{query}").json()["results"]}

    assert ids(api_client(member)) == {mine}
    assert ids(api_client(staff)) == {mine, theirs}
    assert ids(api_client(viewer)) == {mine, theirs}
    assert ids(api_client(staff), f"?committee={Committee.objects.get(name='ITC').id}") == {theirs}
    assert ids(api_client(staff), "?status=requested&status=approved") == {mine, theirs}
    assert ids(api_client(staff), "?search=stool") == {mine, theirs}

    api_client(staff).post(f"/api/v1/loans/{mine}/issue/", {})
    Loan.objects.filter(pk=mine).update(
        due_date=today - timedelta(days=2), needed_from=today - timedelta(days=5)
    )
    assert ids(api_client(staff), "?overdue=true") == {mine}
    assert ids(api_client(staff), "?overdue=false") == {theirs}
    detail = api_client(staff).get(f"/api/v1/loans/{mine}/").json()
    assert detail["is_overdue"] is True and detail["days_overdue"] == 2


@pytest.mark.django_db
def test_loans_cannot_be_deleted_or_replaced_wholesale(member, staff, stool, payload, api_client):
    loan_id = create(api_client(member), payload, (stool, 1)).json()["id"]
    # Neither verb is mapped to a permission, so the fail-closed permission class refuses them,
    # even for OSC staff, before routing would answer 405.
    assert api_client(staff).delete(f"/api/v1/loans/{loan_id}/").status_code == 403
    assert api_client(staff).put(f"/api/v1/loans/{loan_id}/", {}).status_code == 403
    assert Loan.objects.filter(pk=loan_id).exists()


# --- Item stock through the inventory API --------------------------------------------------------
@pytest.mark.django_db
def test_item_api_reports_derived_stock(member, staff, stool, payload, api_client):
    create(api_client(staff), payload, (stool, 4), issue_now=True)
    item = api_client(staff).get(f"/api/v1/items/{stool.id}/").json()
    assert (
        item["owned_qty"],
        item["damaged_qty"],
        item["on_loan"],
        item["in_room"],
        item["available"],
    ) == (
        10,
        1,
        4,
        5,
        5,
    )
    assert api_client(staff).get("/api/v1/items/?in_stock=true").json()["count"] == 1


@pytest.mark.django_db
def test_inventory_edits_cannot_contradict_loans(member, staff, stool, payload, api_client):
    create(api_client(staff), payload, (stool, 4), issue_now=True)
    url = f"/api/v1/items/{stool.id}/"
    assert api_client(staff).patch(url, {"owned_qty": 4}).status_code == 400
    assert api_client(staff).patch(url, {"is_active": False}).status_code == 400
    assert api_client(staff).patch(url, {"owned_qty": 5}).status_code == 200
    assert api_client(staff).delete(url).status_code == 409  # has loan history
    assert Item.objects.filter(pk=stool.pk).exists()
