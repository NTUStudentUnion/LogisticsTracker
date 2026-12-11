import pytest

from apps.catalog.models import Committee, Condition, Location
from apps.catalog.seed import seed_catalog


@pytest.mark.django_db
def test_seed_creates_the_spreadsheet_lists():
    seed_catalog()
    assert Committee.objects.count() == 18
    assert Committee.objects.get(name="OSC").is_operations
    assert Committee.objects.get(is_default_owner=True).name == "STUDENTS UNION"
    assert Location.objects.filter(name="SU Store Room").exists()
    assert Condition.objects.get(name="Lost").stock_effect == Condition.StockEffect.LOST


@pytest.mark.django_db
def test_seed_is_idempotent_and_keeps_renames():
    seed_catalog()
    Committee.objects.filter(name="WIC").update(is_active=False)
    seed_catalog()
    assert Committee.objects.count() == 18
    assert Committee.objects.get(name="WIC").is_active is False
