import pytest

from apps import audit
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee


@pytest.mark.django_db
def test_record_stores_actor_entity_and_changes(make_user):
    user = make_user("ops@example.com", role="OSC Staff")
    committee = Committee.objects.get(name="WIC")
    entry = audit.record(
        user, "committee.updated", committee, "Renamed WIC", {"name": ["WIC", "Women In C"]}
    )
    assert entry.actor == user
    assert entry.actor_label == "ops@example.com"
    assert (entry.entity_type, entry.entity_id) == ("committee", committee.pk)
    assert entry.changes == {"name": ["WIC", "Women In C"]}


@pytest.mark.django_db
def test_record_without_actor_is_a_system_action(seeded):
    entry = audit.record(None, "loan.overdue_reminder_sent", entity_type="loan", entity_id=4)
    assert entry.actor is None
    assert entry.actor_label == "system"


@pytest.mark.django_db
def test_audit_api_requires_the_audit_permission(make_user, api_client):
    audit.record(None, "x.y", entity_type="x", entity_id=1, summary="one")
    member = make_user("m@example.com")
    manager = make_user("mgr@example.com", role="OSC Manager")

    assert api_client(member).get("/api/v1/audit/").status_code == 403
    assert api_client().get("/api/v1/audit/").status_code == 401

    response = api_client(manager).get("/api/v1/audit/?action=x")
    assert response.status_code == 200
    assert response.json()["count"] == AuditEntry.objects.filter(action__startswith="x").count()


# --- via: work done on someone's behalf ---------------------------------------------------------
@pytest.mark.django_db
def test_entries_have_no_via_by_default(make_user):
    user = make_user("ops@example.com", role="OSC Staff")
    entry = audit.record(user, "x.y", entity_type="x", entity_id=1, summary="direct")
    assert entry.via == ""
    assert audit.current_via() == ""


@pytest.mark.django_db
def test_via_tags_every_entry_written_inside_the_block(make_user):
    user = make_user("ops@example.com", role="OSC Staff")
    with audit.via("MCP: Laptop assistant"):
        first = audit.record(user, "x.one", entity_type="x", entity_id=1, summary="one")
        second = audit.record(None, "x.two", entity_type="x", entity_id=2, summary="two")
    after = audit.record(user, "x.three", entity_type="x", entity_id=3, summary="three")

    assert first.via == second.via == "MCP: Laptop assistant"
    assert after.via == ""
    first.refresh_from_db()
    assert first.via == "MCP: Laptop assistant"  # stored, not just set on the instance


@pytest.mark.django_db
def test_via_is_restored_after_an_error_and_when_blocks_nest(seeded):
    with pytest.raises(RuntimeError), audit.via("MCP: outer"):
        with audit.via("MCP: inner"):
            assert audit.current_via() == "MCP: inner"
        assert audit.current_via() == "MCP: outer"
        raise RuntimeError("boom")
    assert audit.current_via() == ""


@pytest.mark.django_db
def test_via_is_cut_to_the_column_length(seeded):
    with audit.via("MCP: " + "k" * 200):
        entry = audit.record(None, "x.y", entity_type="x", entity_id=1, summary="long")
    assert len(entry.via) == 80
    entry.refresh_from_db()  # the database accepted it


@pytest.mark.django_db
def test_via_does_not_leak_into_another_thread(seeded):
    """Each request runs on its own thread; a tag set on one must never colour another's."""
    import threading

    seen: list[str] = []
    with audit.via("MCP: this thread only"):
        worker = threading.Thread(target=lambda: seen.append(audit.current_via()))
        worker.start()
        worker.join()
    assert seen == [""]


@pytest.mark.django_db
def test_services_tag_their_entries_without_knowing_about_via(member, today):
    """The point of the contextvar: an unchanged service is tagged by an outer `with`."""
    from apps.catalog.models import Location
    from apps.inventory.models import Item
    from apps.loans import services as loans

    item = Item.objects.create(
        name="Folding table",
        owner=Committee.objects.get(name="OSC"),
        location=Location.objects.first(),
        owned_qty=5,
    )
    with audit.via("MCP: Phone assistant"):
        loan = loans.create_loan(
            user=member,
            committee=Committee.objects.get(name="WIC"),
            contact_name="Wendy",
            needed_from=today,
            due_date=today,
            lines=[{"item": item, "qty": 1}],
        )
    entry = AuditEntry.objects.get(entity_type="loan", entity_id=loan.pk)
    assert entry.via == "MCP: Phone assistant"
    assert entry.actor == member


@pytest.mark.django_db
def test_audit_api_exposes_via_and_can_search_it(make_user, api_client):
    manager = make_user("mgr@example.com", role="OSC Manager")
    with audit.via("MCP: Laptop assistant"):
        audit.record(None, "loan.approved", entity_type="loan", entity_id=1, summary="tagged")
    audit.record(None, "loan.approved", entity_type="loan", entity_id=2, summary="plain")

    client = api_client(manager)
    results = client.get("/api/v1/audit/?action=loan.approved").json()["results"]
    assert {row["summary"]: row["via"] for row in results} == {
        "tagged": "MCP: Laptop assistant",
        "plain": "",
    }
    found = client.get("/api/v1/audit/?search=Laptop").json()["results"]
    assert [row["summary"] for row in found] == ["tagged"]
