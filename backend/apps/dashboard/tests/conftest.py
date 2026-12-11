from datetime import timedelta

import pytest

from apps.catalog.models import Committee, Location
from apps.inventory.models import Item
from apps.loans.models import Loan


@pytest.fixture
def chair(seeded):
    return Item.objects.create(
        name="Chair",
        owner=Committee.objects.get(is_default_owner=True),
        location=Location.objects.get(name="Athena"),
        owned_qty=10,
    )


@pytest.fixture
def make_loan(api_client, staff, chair, today):
    """Create a loan for a committee through the API. `state` is requested, out or overdue."""

    def _make(committee="WIC", state="requested", qty=1):
        committee_id = Committee.objects.get(name=committee).id
        body = {
            "committee": committee_id,
            "contact_name": "Someone",
            "needed_from": str(today - timedelta(days=10)),
            "due_date": str(today + timedelta(days=5)),
            "lines": [{"item": chair.id, "qty": qty}],
        }
        if state != "requested":
            body["issue_now"] = True
        response = api_client(staff).post("/api/v1/loans/", body)
        assert response.status_code == 201, response.json()
        loan = Loan.objects.get(pk=response.json()["id"])
        if state == "overdue":
            Loan.objects.filter(pk=loan.pk).update(due_date=today - timedelta(days=3))
            loan.refresh_from_db()
        return loan

    return _make
