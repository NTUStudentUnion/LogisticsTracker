from datetime import timedelta

import pytest

from apps.catalog.models import Committee, Location


@pytest.fixture
def wic(seeded):
    return Committee.objects.get(name="WIC")


@pytest.fixture
def athena(seeded):
    return Location.objects.get(name="Athena")


@pytest.fixture
def payload(today, wic, athena):
    """A valid storage request body (WIC putting 6 folding chairs in); override per test."""

    def _payload(**overrides):
        body = {
            "committee": wic.id,
            "direction": "put_in",
            "name": "Folding chair",
            "qty": 6,
            "location": athena.id,
            "contact_name": "Wendy Member",
            "contact_email": "wendy.contact@example.com",
            "remove_by": str(today + timedelta(days=30)),
            "remarks": "After the orientation camp",
        }
        body.update(overrides)
        return body

    return _payload


@pytest.fixture
def put_in(api_client, staff, payload):
    """Record `qty` items as already put in (OSC walk-in) and return the response body."""

    def _put_in(qty=6, **overrides):
        response = api_client(staff).post(
            "/api/v1/storage/entries/",
            payload(qty=qty, record_now=True, **overrides),
        )
        assert response.status_code == 201, response.json()
        return response.json()

    return _put_in
