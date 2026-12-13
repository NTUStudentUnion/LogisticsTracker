"""Migration 0003 gives committees that already exist their full names and divisions, once."""

import importlib

import pytest
from django.apps import apps

from apps.catalog.models import Committee, Division
from apps.catalog.seed import COMMITTEES, seed_catalog

migration = importlib.import_module("apps.catalog.migrations.0003_fill_committee_full_names")


def test_the_frozen_table_equals_the_seed():
    """The migration keeps its own copy so it never changes; today the two must agree."""
    seed = {name: (full, str(division)) for name, full, division, *_ in COMMITTEES}
    assert seed == migration.FULL_NAMES


@pytest.mark.django_db
def test_it_fills_blanks_and_nothing_else():
    seed_catalog()
    Committee.objects.update(full_name="", division="")  # as the rows were before 0002
    Committee.objects.filter(name="WIC").update(full_name="Our own name", division="")
    Committee.objects.filter(name="RPC").update(division=Division.FINANCE)

    migration.fill_blanks(apps, None)

    osc = Committee.objects.get(name="OSC")
    assert (osc.full_name, osc.division) == ("Operations Support Committee", Division.SECRETARIAT)
    wic = Committee.objects.get(name="WIC")
    assert wic.full_name == "Our own name"  # set already: kept
    assert wic.division == Division.POLICY  # blank: filled
    rpc = Committee.objects.get(name="RPC")
    assert rpc.division == Division.FINANCE  # set already: kept
    assert Committee.objects.get(name="STUDENTS UNION").division == ""


@pytest.mark.django_db
def test_it_matches_a_short_name_ignoring_capitals_and_skips_unknown_committees():
    Committee.objects.all().delete()
    Committee.objects.create(name="wic")
    Committee.objects.create(name="Brand new committee")
    migration.fill_blanks(apps, None)
    assert Committee.objects.get(name="wic").full_name == "Wellbeing Initiatives Committee"
    assert Committee.objects.get(name="Brand new committee").full_name == ""


@pytest.mark.django_db
def test_running_it_twice_changes_nothing():
    seed_catalog()
    Committee.objects.update(full_name="", division="")
    migration.fill_blanks(apps, None)
    before = list(Committee.objects.order_by("id").values_list("full_name", "division"))
    migration.fill_blanks(apps, None)
    assert list(Committee.objects.order_by("id").values_list("full_name", "division")) == before
