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
