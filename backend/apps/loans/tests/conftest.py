from datetime import timedelta

import pytest
from django.utils import timezone

from apps.catalog.models import Committee, Condition, Location
from apps.inventory.models import Item
from apps.loans.stock import with_stock


@pytest.fixture
def today():
    return timezone.localdate()


@pytest.fixture
def stool(seeded):
    """10 owned, 1 damaged: 9 usable."""
    return Item.objects.create(
        name="Stool",
        owner=Committee.objects.get(is_default_owner=True),
        location=Location.objects.get(name="SU Store Room"),
        owned_qty=10,
        damaged_qty=1,
    )


@pytest.fixture
def table(seeded):
    return Item.objects.create(
        name="Table",
        owner=Committee.objects.get(is_default_owner=True),
        location=Location.objects.get(name="Athena"),
        owned_qty=4,
    )


@pytest.fixture
def member(make_user):
    return make_user("member@example.com", committees=["WIC"], display_name="Wendy Member")


@pytest.fixture
def staff(make_user):
    return make_user("staff@example.com", role="OSC Staff", committees=["OSC"])


@pytest.fixture
def condition():
    return lambda name: Condition.objects.get(name=name)


@pytest.fixture
def stock():
    """Current derived numbers for an item."""

    def _stock(item):
        return with_stock(Item.objects.filter(pk=item.pk)).get()

    return _stock


@pytest.fixture
def payload(today, member):
    """A valid request body; override pieces per test."""

    def _payload(*lines, **overrides):
        body = {
            "committee": Committee.objects.get(name="WIC").id,
            "contact_name": "Wendy Member",
            "contact_email": "wendy.contact@example.com",
            "contact_phone": "9123 4567",
            "purpose": "Orientation booth",
            "needed_from": str(today + timedelta(days=1)),
            "due_date": str(today + timedelta(days=4)),
            "lines": [{"item": item.id, "qty": qty} for item, qty in lines],
        }
        body.update(overrides)
        return body

    return _payload
