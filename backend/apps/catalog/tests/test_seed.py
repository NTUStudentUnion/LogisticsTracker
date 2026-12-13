import pytest

from apps.catalog.models import Committee, Condition, Division, Location
from apps.catalog.seed import COMMITTEES, seed_catalog


@pytest.mark.django_db
def test_seed_creates_the_spreadsheet_lists():
    seed_catalog()
    assert Committee.objects.count() == len(COMMITTEES) == 20
    assert Committee.objects.get(name="OSC").is_operations
    assert Committee.objects.get(is_default_owner=True).name == "STUDENTS UNION"
    assert Location.objects.filter(name="SU Store Room").exists()
    assert Condition.objects.get(name="Lost").stock_effect == Condition.StockEffect.LOST


@pytest.mark.django_db
def test_seed_is_idempotent_and_keeps_renames():
    seed_catalog()
    Committee.objects.filter(name="WIC").update(is_active=False)
    seed_catalog()
    assert Committee.objects.count() == len(COMMITTEES)
    assert Committee.objects.get(name="WIC").is_active is False


@pytest.mark.django_db
def test_every_committee_has_a_full_name_and_a_division_but_the_union_itself():
    seed_catalog()
    for committee in Committee.objects.all():
        assert committee.full_name, committee.name
        assert committee.full_name != committee.name, committee.name
        if committee.name == "STUDENTS UNION":
            assert committee.division == ""
        else:
            assert committee.division in Division.values, committee.name


@pytest.mark.django_db
def test_every_division_has_a_committee_and_the_names_are_the_unions_own():
    """The divisions and a few full names, as ntususg.org gives them."""
    seed_catalog()
    assert {c.division for c in Committee.objects.exclude(division="")} == set(Division.values)
    full = dict(Committee.objects.values_list("name", "full_name"))
    assert full["OSC"] == "Operations Support Committee"
    assert full["MODE"] == "Ministerial Open Discussion and Events Committee"
    assert full["USO"] == "Union Strategy Office"
    assert full["PRC"] == "Public Relations Committee"
    assert full["OLC"] == "Orientation Liaison Committee"


@pytest.mark.django_db
def test_seed_never_overwrites_what_an_administrator_changed():
    seed_catalog()
    Committee.objects.filter(name="WIC").update(
        full_name="Wellbeing Committee", division=Division.FINANCE
    )
    Committee.objects.filter(name="RPC").update(full_name="", division="")
    seed_catalog()  # runs on every deploy
    wic = Committee.objects.get(name="WIC")
    assert (wic.full_name, wic.division) == ("Wellbeing Committee", Division.FINANCE)
    rpc = Committee.objects.get(name="RPC")
    assert (rpc.full_name, rpc.division) == ("", "")  # cleared on purpose, left cleared
