"""The storage steps as tools: request, cancel, approve, reject and complete.

Each step calls the same service as the REST API, so these tests prove the parts a tool adds (who
may call it, which entries it can reach, the arguments, the shape of the answer, the audit tag) and
that what the service does is unchanged by the way in: a step done through a tool queues the same
emails and writes the same audit entries as the REST call for it, and a step the service refuses
leaves nothing behind.
"""

from datetime import timedelta

import pytest

from apps.accounts.models import Role
from apps.catalog.models import Committee, Location
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.tests.helpers import VIA, Untouched, audited, effects, mail
from apps.mcp.tools import storage as storage_tools
from apps.notifications.models import EmailMessage
from apps.storage.models import StorageEntry, StorageStatus

pytestmark = pytest.mark.django_db

STORAGE_WRITES = {
    "request_storage_entry": (("storage.request", "storage.manage"), False),
    "cancel_storage_entry": (("storage.request", "storage.manage"), True),
    "approve_storage_entry": (("storage.manage",), False),
    "reject_storage_entry": (("storage.manage",), True),
    "complete_storage_entry": (("storage.manage",), True),
}


@pytest.fixture
def osc_entry(make_entry, staff):
    return make_entry(staff, "Banner", 2, committee="OSC", location="SU Room")


def committee_id(name: str) -> int:
    return Committee.objects.get(name=name).pk


def location_id(name: str) -> int:
    return Location.objects.get(name=name).pk


def request_arguments(today, **overrides) -> dict:
    """A valid `request_storage_entry` call: WIC putting 6 folding chairs into Athena."""
    return {
        "committee_id": committee_id("WIC"),
        "direction": "put_in",
        "name": "Folding chair",
        "qty": 6,
        "location_id": location_id("Athena"),
        "contact_name": "Wendy Member",
        "contact_email": "wendy.contact@example.com",
        "remove_by": (today + timedelta(days=30)).isoformat(),
        "remarks": "After the orientation camp",
        **overrides,
    }


def stored(call, server, **filters) -> dict[str, int]:
    """What `list_stored_items` says is stored: {item name: quantity}."""
    page = call(server, "list_stored_items", **filters)
    return {row["name"]: row["stored_qty"] for row in page["items"]}


# --- What the tools are -------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(STORAGE_WRITES))
def test_each_storage_step_is_a_write_tool_needing_what_its_rest_action_needs(name):
    spec = registry.get(name)
    permissions, destructive = STORAGE_WRITES[name]
    assert spec.write is True and spec.permissions == permissions
    assert spec.annotations()["readOnlyHint"] is False
    assert spec.annotations()["destructiveHint"] is destructive
    assert spec.annotations()["idempotentHint"] is False
    assert "has agreed" in spec.description  # it tells the model to confirm first


def test_the_steps_are_offered_only_to_a_key_that_can_use_them(
    make_server, member, staff, viewer, admin
):
    def shown(user, scope):
        names = {tool["name"] for tool in make_server(user, scope).list_tools()}
        return names & set(STORAGE_WRITES)

    assert shown(member, "read") == shown(staff, "read") == shown(admin, "read") == set()
    assert shown(member, "read_write") == {"request_storage_entry", "cancel_storage_entry"}
    assert shown(viewer, "read_write") == set()
    assert shown(staff, "read_write") == shown(admin, "read_write") == set(STORAGE_WRITES)


def test_the_descriptions_say_that_only_completing_changes_what_is_stored():
    for name in ("approve_storage_entry", "request_storage_entry"):
        assert "completed" in registry.get(name).description
    assert "step that changes what is stored" in registry.get("complete_storage_entry").description


# --- request_storage_entry ----------------------------------------------------------------------
def test_a_member_requests_to_put_items_in(make_server, call, member, staff, today):
    server = make_server(member, "read_write")
    result = call(server, "request_storage_entry", **request_arguments(today))

    entry = StorageEntry.objects.get()
    assert (result["id"], result["reference"]) == (entry.pk, f"ST-{entry.pk:05d}")
    assert result["status"] == "requested" and result["direction"] == "put_in"
    assert (result["name"], result["qty"], result["location_name"]) == (
        "Folding chair",
        6,
        "Athena",
    )
    assert result["committee_name"] == "WIC" and result["contact_name"] == "Wendy Member"
    assert result["remove_by"] == str(today + timedelta(days=30))
    assert result["actions"] == {
        "approve": False,
        "reject": False,
        "complete": False,
        "cancel": True,
        "edit": True,
    }
    assert entry.requested_by == member
    assert stored(call, server) == {}  # asking changes nothing that is stored


def test_the_answer_to_a_step_is_the_entry_as_get_storage_entry_shows_it(
    make_server, call, member, today
):
    server = make_server(member, "read_write")
    result = call(server, "request_storage_entry", **request_arguments(today))
    assert set(result) == set(storage_tools.DETAIL_FIELDS)
    assert call(server, "get_storage_entry", id=result["id"]) == result


def test_a_request_is_audited_as_the_person_through_the_key_and_emails_who_rest_emails(
    make_server, call, member, staff, today
):
    call(make_server(member, "read_write"), "request_storage_entry", **request_arguments(today))
    entry = audited("storage.requested")[0]
    assert entry.actor == member and entry.via == VIA
    assert mail() == [
        ("storage.request_received", "member@example.com"),
        ("storage.request_received", "wendy.contact@example.com"),
        ("storage.requested", "staff@example.com"),
    ]


def test_optional_details_may_be_left_out_and_text_is_trimmed(make_server, call, member, today):
    arguments = request_arguments(today, name="  Folding chair ", contact_name=" Wendy ")
    for name in ("contact_email", "remove_by", "remarks"):
        del arguments[name]
    result = call(make_server(member, "read_write"), "request_storage_entry", **arguments)
    assert result["name"] == "Folding chair" and result["contact_name"] == "Wendy"
    assert result["remove_by"] is None and result["contact_email"] == ""


def test_staff_may_request_for_any_committee(make_server, call, staff, today):
    result = call(
        make_server(staff, "read_write"),
        "request_storage_entry",
        **request_arguments(today, committee_id=committee_id("ITC")),
    )
    assert result["committee_name"] == "ITC" and result["actions"]["approve"] is True


def test_a_member_cannot_request_for_another_committee(make_server, call_refused, member, today):
    before = Untouched()
    error = call_refused(
        make_server(member, "read_write"),
        "request_storage_entry",
        **request_arguments(today, committee_id=committee_id("ITC")),
    )
    assert error == {"code": "forbidden", "detail": "You can only act for your own committees."}
    assert before == Untouched()


def test_a_take_out_is_matched_to_what_is_stored_ignoring_capitals(
    make_server, call, make_entry, member, today
):
    make_entry(member, "Folding chair", 6, state="completed")
    arguments = request_arguments(today, direction="took_out", name="folding CHAIR", qty=6)
    del arguments["remove_by"]  # only a put-in has one
    result = call(make_server(member, "read_write"), "request_storage_entry", **arguments)
    assert result["direction"] == "took_out" and result["name"] == "Folding chair"


# What a request can get wrong, as a function of `today` so that the dates are real.
REQUEST_PROBLEMS = {
    "unknown committee": (lambda today: {"committee_id": 999999}, "no active committee"),
    "unknown location": (lambda today: {"location_id": 999999}, "no active location"),
    "blank name": (lambda today: {"name": "   "}, "name cannot be blank"),
    "blank contact": (lambda today: {"contact_name": "   "}, "contact_name cannot be blank"),
    "bad email": (lambda today: {"contact_email": "not an address"}, "not a valid email address"),
    "impossible date": (
        lambda today: {"remove_by": "2099-02-31"},
        "2099-02-31 is not a real date",
    ),
    "removal date in the past": (
        lambda today: {"remove_by": (today - timedelta(days=1)).isoformat()},
        "removal date cannot be in the past",
    ),
    "take-out with nothing stored": (
        lambda today: {"direction": "took_out", "remove_by": None},
        "0 Folding chair stored at Athena",
    ),
}


@pytest.mark.parametrize("problem", sorted(REQUEST_PROBLEMS))
def test_a_request_the_service_or_the_arguments_refuse_changes_nothing(
    problem, make_server, call_refused, member, today
):
    overrides, complaint = REQUEST_PROBLEMS[problem]
    arguments = {
        key: value
        for key, value in request_arguments(today, **overrides(today)).items()
        if value is not None
    }
    before = Untouched()
    error = call_refused(make_server(member, "read_write"), "request_storage_entry", **arguments)
    assert complaint in error["detail"]
    assert before == Untouched()  # no entry, no email, no audit entry


def test_a_removal_date_belongs_to_a_put_in_only(make_server, call_refused, member, today):
    before = Untouched()
    error = call_refused(
        make_server(member, "read_write"),
        "request_storage_entry",
        **request_arguments(today, direction="took_out"),
    )
    assert error["code"] == "bad_dates" and "Only items being put in" in error["detail"]
    assert before == Untouched()


def test_an_inactive_committee_or_location_cannot_be_requested(
    make_server, call_refused, member, today
):
    server = make_server(member, "read_write")
    Location.objects.filter(name="Athena").update(is_active=False)
    error = call_refused(server, "request_storage_entry", **request_arguments(today))
    assert error["code"] == "not_found" and "list_locations" in error["detail"]
    Location.objects.filter(name="Athena").update(is_active=True)
    Committee.objects.filter(name="WIC").update(is_active=False)
    error = call_refused(server, "request_storage_entry", **request_arguments(today))
    assert error["code"] == "not_found" and "list_committees" in error["detail"]
    assert StorageEntry.objects.count() == 0


# --- cancel_storage_entry -----------------------------------------------------------------------
def test_a_member_cancels_their_own_request_and_the_osc_team_is_told(
    make_server, call, make_entry, member
):
    entry = make_entry(member)
    EmailMessage.objects.all().delete()
    result = call(make_server(member, "read_write"), "cancel_storage_entry", id=entry.pk)
    assert result["status"] == "cancelled" and result["actions"]["cancel"] is False
    assert mail() == [("storage.cancelled_by_requester", "staff@example.com")]
    assert audited("storage.cancelled")[0].via == VIA


def test_staff_cancel_an_approved_entry_with_a_reason_and_the_requester_is_emailed(
    make_server, call, make_entry, member, staff
):
    entry = make_entry(member, state="approved")
    EmailMessage.objects.all().delete()
    result = call(
        make_server(staff, "read_write"),
        "cancel_storage_entry",
        reference=entry.reference,
        reason="No room that week",
    )
    assert result["status"] == "cancelled" and result["decision_note"] == "No room that week"
    assert result["decided_by_name"] == staff.display_name
    assert mail() == [("storage.cancelled", "member@example.com")]
    assert "No room that week" in EmailMessage.objects.get().body_text


def test_a_member_cannot_cancel_another_committees_entry_and_learns_nothing_of_it(
    make_server, call_refused, osc_entry, member
):
    before = Untouched()
    server = make_server(member, "read_write")
    for arguments in ({"id": osc_entry.pk}, {"reference": osc_entry.reference}):
        error = call_refused(server, "cancel_storage_entry", **arguments)
        assert error["code"] == "not_found" and osc_entry.reference not in error["detail"]
    assert before == Untouched()


def test_being_able_to_see_every_entry_is_not_being_able_to_cancel_every_entry(
    make_user, make_server, call, call_refused, osc_entry, make_entry
):
    Role.objects.create(name="Watcher", permissions=["storage.view_all", "storage.request"])
    watcher = make_user("watcher@example.com", role="Watcher", committees=["WIC"])
    server = make_server(watcher, "read_write")
    assert call(server, "get_storage_entry", id=osc_entry.pk)["reference"] == osc_entry.reference
    before = Untouched()
    error = call_refused(server, "cancel_storage_entry", id=osc_entry.pk)
    assert error == {"code": "forbidden", "detail": "You can only act for your own committees."}
    assert before == Untouched()
    own = make_entry(watcher)
    assert call(server, "cancel_storage_entry", id=own.pk)["status"] == "cancelled"


@pytest.mark.parametrize("state", ["completed", "rejected", "cancelled"])
def test_only_an_entry_that_is_still_open_can_be_cancelled(
    state, make_server, call_refused, make_entry, member
):
    entry = make_entry(member, state=state)
    before = Untouched()
    error = call_refused(make_server(member, "read_write"), "cancel_storage_entry", id=entry.pk)
    assert error["code"] == "wrong_status" and "still open" in error["detail"]
    assert before == Untouched()


# --- approve_storage_entry ----------------------------------------------------------------------
def test_staff_approve_a_request_and_the_requester_is_emailed(
    make_server, call, make_entry, member, staff
):
    entry = make_entry(member, contact_email="wendy.contact@example.com")
    EmailMessage.objects.all().delete()
    result = call(
        make_server(staff, "read_write"),
        "approve_storage_entry",
        id=entry.pk,
        note="Bring a trolley",
    )
    assert result["status"] == "approved" and result["decision_note"] == "Bring a trolley"
    assert result["decided_by_name"] == staff.display_name
    assert result["actions"]["complete"] is True and result["actions"]["approve"] is False
    approved = EmailMessage.objects.filter(event="storage.approved")
    assert sorted(approved.values_list("to_email", flat=True)) == [
        "member@example.com",
        "wendy.contact@example.com",
    ]
    assert "Bring a trolley" in approved.first().body_text
    audit = audited("storage.approved")[0]
    assert audit.actor == staff and audit.via == VIA


def test_approving_does_not_change_what_is_stored(make_server, call, make_entry, member, staff):
    entry = make_entry(member)
    call(make_server(staff, "read_write"), "approve_storage_entry", reference=entry.reference)
    assert stored(call, make_server(staff, "read_write")) == {}


def test_a_take_out_that_can_no_longer_be_served_cannot_be_approved(
    make_server, call_refused, make_entry, member, staff
):
    make_entry(member, "Folding chair", 6, state="completed")
    waiting = make_entry(member, "Folding chair", 6, direction="took_out")
    taken = make_entry(member, "Folding chair", 6, direction="took_out", state="completed")
    assert taken.status == StorageStatus.COMPLETED  # nothing is stored any more
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "approve_storage_entry", id=waiting.pk)
    assert error["code"] == "insufficient_stored" and "cannot be taken out" in error["detail"]
    assert before == Untouched()


@pytest.mark.parametrize("state", ["approved", "completed", "rejected", "cancelled"])
def test_only_a_requested_entry_can_be_approved(
    state, make_server, call_refused, make_entry, member, staff
):
    entry = make_entry(member, state=state)
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "approve_storage_entry", id=entry.pk)
    assert error == {"code": "wrong_status", "detail": "Only requested items can be approved."}
    assert before == Untouched()


# --- reject_storage_entry -----------------------------------------------------------------------
def test_staff_reject_a_request_and_the_requester_is_emailed_the_reason(
    make_server, call, make_entry, member, staff
):
    entry = make_entry(member)
    EmailMessage.objects.all().delete()
    result = call(
        make_server(staff, "read_write"), "reject_storage_entry", id=entry.pk, reason="No room"
    )
    assert result["status"] == "rejected" and result["decision_note"] == "No room"
    assert mail() == [("storage.rejected", "member@example.com")]
    assert "No room" in EmailMessage.objects.get().body_text
    audit = audited("storage.rejected")[0]
    assert audit.via == VIA and audit.changes == {"reason": "No room"}


def test_a_reason_is_required(make_server, call_refused, make_entry, member, staff):
    entry = make_entry(member)
    server = make_server(staff, "read_write")
    before = Untouched()
    for arguments in ({"id": entry.pk}, {"id": entry.pk, "reason": ""}):
        with pytest.raises(ProtocolError) as caught:  # the schema asks for one
            server.call_tool("reject_storage_entry", arguments)
        assert caught.value.code == INVALID_PARAMS
    error = call_refused(server, "reject_storage_entry", id=entry.pk, reason="   ")
    assert error == {"code": "reason_required", "detail": "Please give a reason."}
    assert before == Untouched()


def test_only_a_requested_entry_can_be_rejected(
    make_server, call_refused, make_entry, member, staff
):
    entry = make_entry(member, state="approved")
    before = Untouched()
    error = call_refused(
        make_server(staff, "read_write"), "reject_storage_entry", id=entry.pk, reason="No"
    )
    assert error["code"] == "wrong_status"
    assert before == Untouched()


# --- complete_storage_entry ---------------------------------------------------------------------
def test_completing_a_put_in_adds_to_what_is_stored(
    make_server, call, make_entry, member, staff, today
):
    entry = make_entry(member, "Folding chair", 6, state="approved")
    server = make_server(staff, "read_write")
    EmailMessage.objects.all().delete()
    result = call(server, "complete_storage_entry", id=entry.pk)

    assert result["status"] == "completed" and result["date"] == str(today)
    assert result["actions"] == {
        "approve": False,
        "reject": False,
        "complete": False,
        "cancel": False,
        "edit": True,
    }
    assert stored(call, server) == {"Folding chair": 6}
    assert mail() == [("storage.completed", "member@example.com")]
    audit = audited("storage.completed")[0]
    assert audit.actor == staff and audit.via == VIA


def test_completing_a_take_out_removes_from_what_is_stored_and_a_requested_one_is_decided_too(
    make_server, call, make_entry, member, staff, today
):
    make_entry(member, "Folding chair", 6, state="completed")
    out = make_entry(member, "Folding chair", 4, direction="took_out")
    server = make_server(staff, "read_write")
    result = call(
        server,
        "complete_storage_entry",
        id=out.pk,
        date=(today - timedelta(days=1)).isoformat(),
    )
    assert result["status"] == "completed" and result["date"] == str(today - timedelta(days=1))
    assert result["decided_by_name"] == staff.display_name  # completing it decided it
    assert stored(call, server) == {"Folding chair": 2}


def test_a_take_out_cannot_be_completed_when_too_little_is_stored(
    make_server, call_refused, make_entry, member, staff
):
    make_entry(member, "Folding chair", 6, state="completed")
    first = make_entry(member, "Folding chair", 6, direction="took_out")
    second = make_entry(member, "Folding chair", 6, direction="took_out")
    server = make_server(staff, "read_write")
    assert server.call_tool("complete_storage_entry", {"id": first.pk})["isError"] is False
    before = Untouched()
    error = call_refused(server, "complete_storage_entry", id=second.pk)
    assert error["code"] == "insufficient_stored"
    assert before == Untouched()


def test_the_date_it_happened_cannot_be_in_the_future(
    make_server, call_refused, make_entry, member, staff, today
):
    entry = make_entry(member, state="approved")
    before = Untouched()
    error = call_refused(
        make_server(staff, "read_write"),
        "complete_storage_entry",
        id=entry.pk,
        date=(today + timedelta(days=1)).isoformat(),
    )
    assert error["code"] == "bad_dates"
    assert before == Untouched()


@pytest.mark.parametrize("state", ["completed", "rejected", "cancelled"])
def test_only_an_open_entry_can_be_completed(
    state, make_server, call_refused, make_entry, member, staff
):
    entry = make_entry(member, state=state)
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "complete_storage_entry", id=entry.pk)
    assert error["code"] == "wrong_status"
    assert before == Untouched()


# --- Who may use the steps ----------------------------------------------------------------------
def arguments_for(name: str, entry, today) -> dict:
    return {
        "request_storage_entry": request_arguments(today),
        "cancel_storage_entry": {"id": entry.pk},
        "approve_storage_entry": {"id": entry.pk},
        "reject_storage_entry": {"id": entry.pk, "reason": "No"},
        "complete_storage_entry": {"id": entry.pk},
    }[name]


@pytest.mark.parametrize("name", sorted(STORAGE_WRITES))
def test_a_read_only_key_is_refused_every_step_even_with_a_valid_request(
    name, make_server, call_refused, make_entry, member, admin, today
):
    entry = make_entry(member)
    before = Untouched()
    error = call_refused(make_server(admin, "read"), name, **arguments_for(name, entry, today))
    assert error["code"] == "forbidden" and "read only" in error["detail"]
    assert before == Untouched()


@pytest.mark.parametrize(
    "name", ["approve_storage_entry", "reject_storage_entry", "complete_storage_entry"]
)
@pytest.mark.parametrize("who", ["member", "viewer"])
def test_the_staff_steps_are_refused_to_a_role_without_storage_manage(
    name, who, make_server, call_refused, make_entry, member, viewer, today
):
    entry = make_entry(member)
    user = {"member": member, "viewer": viewer}[who]
    before = Untouched()
    error = call_refused(make_server(user, "read_write"), name, **arguments_for(name, entry, today))
    assert error["code"] == "forbidden" and "your role does not include it" in error["detail"]
    assert before == Untouched()


@pytest.mark.parametrize("name", ["request_storage_entry", "cancel_storage_entry"])
def test_a_viewer_cannot_request_or_cancel(
    name, make_server, call_refused, make_entry, member, viewer, today
):
    entry = make_entry(member)
    before = Untouched()
    error = call_refused(
        make_server(viewer, "read_write"), name, **arguments_for(name, entry, today)
    )
    assert error["code"] == "forbidden" and "your role does not include it" in error["detail"]
    assert before == Untouched()


# --- The shape of what is accepted --------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("request_storage_entry", {"surprise": 1}),
        ("request_storage_entry", {"direction": "sideways"}),
        ("request_storage_entry", {"qty": 0}),
        ("request_storage_entry", {"qty": 100001}),
        ("request_storage_entry", {"qty": "6"}),
        ("request_storage_entry", {"name": ""}),
        ("request_storage_entry", {"name": "x" * 121}),
        ("request_storage_entry", {"contact_name": "x" * 121}),
        ("request_storage_entry", {"remarks": "x" * 2001}),
        ("request_storage_entry", {"remove_by": "next month"}),
        ("request_storage_entry", {"committee_id": 0}),
        ("request_storage_entry", {"location_id": 2**40}),
        ("cancel_storage_entry", {"surprise": 1}),
        ("cancel_storage_entry", {"reason": "x" * 1001}),
        ("approve_storage_entry", {"note": "x" * 1001}),
        ("complete_storage_entry", {"date": "yesterday"}),
    ],
)
def test_arguments_outside_the_schema_are_invalid_params_and_nothing_runs(
    name, bad, make_server, make_entry, member, admin, today
):
    entry = make_entry(member)
    arguments = {**arguments_for(name, entry, today), **bad}
    before = Untouched()
    with pytest.raises(ProtocolError) as caught:
        make_server(admin, "read_write").call_tool(name, arguments)
    assert caught.value.code == INVALID_PARAMS
    assert before == Untouched()


@pytest.mark.parametrize(
    "name",
    [
        "cancel_storage_entry",
        "approve_storage_entry",
        "reject_storage_entry",
        "complete_storage_entry",
    ],
)
def test_a_step_needs_the_entry_named_by_exactly_one_of_id_and_reference(
    name, make_server, call_refused, make_entry, member, admin, today
):
    entry = make_entry(member)
    server = make_server(admin, "read_write")
    extra = {"reason": "No"} if name == "reject_storage_entry" else {}
    before = Untouched()
    for given in ({}, {"id": entry.pk, "reference": entry.reference}):
        error = call_refused(server, name, **given, **extra)
        assert error["code"] == "invalid" and "exactly one of id or reference" in error["detail"]
    assert call_refused(server, name, id=999999, **extra)["code"] == "not_found"
    assert call_refused(server, name, reference="LN-00001", **extra)["code"] == "invalid"
    assert before == Untouched()


def test_the_limits_match_the_rest_serializers():
    properties = registry.get("request_storage_entry").input_schema["properties"]
    assert properties["name"]["maxLength"] == 120
    assert properties["contact_name"]["maxLength"] == 120


# --- The same effects as the REST API -----------------------------------------------------------
def test_every_step_queues_the_emails_and_audit_entries_the_rest_api_does(
    make_server, make_entry, api_client, member, staff, today
):
    """Do each step to one entry through REST and to an identical one through the tool, and compare
    what each left behind."""

    def server_of(user):
        return make_server(user, "read_write")

    def twin(state, **fields):
        return make_entry(member, state=state, **fields), make_entry(member, state=state, **fields)

    base = "/api/v1/storage/entries"
    rest_create = {
        "committee": committee_id("WIC"),
        "direction": "put_in",
        "name": "Folding chair",
        "qty": 6,
        "location": location_id("Athena"),
        "contact_name": "Wendy",
        "contact_email": "wendy.contact@example.com",
    }
    tool_create = request_arguments(today, contact_name="Wendy")
    del tool_create["remove_by"], tool_create["remarks"]

    cases = [  # (label, REST call, tool call, the state each entry starts in)
        (
            "request",
            lambda _: api_client(member).post(f"{base}/", rest_create, format="json"),
            lambda _: server_of(member).call_tool("request_storage_entry", tool_create),
            None,
        ),
        (
            "approve",
            lambda e: api_client(staff).post(f"{base}/{e.pk}/approve/", {"note": "Ok"}),
            lambda e: server_of(staff).call_tool(
                "approve_storage_entry", {"id": e.pk, "note": "Ok"}
            ),
            "requested",
        ),
        (
            "reject",
            lambda e: api_client(staff).post(f"{base}/{e.pk}/reject/", {"note": "No"}),
            lambda e: server_of(staff).call_tool(
                "reject_storage_entry", {"id": e.pk, "reason": "No"}
            ),
            "requested",
        ),
        (
            "cancel as the requester",
            lambda e: api_client(member).post(f"{base}/{e.pk}/cancel/", {}),
            lambda e: server_of(member).call_tool("cancel_storage_entry", {"id": e.pk}),
            "approved",
        ),
        (
            "cancel as staff",
            lambda e: api_client(staff).post(f"{base}/{e.pk}/cancel/", {"note": "x"}),
            lambda e: server_of(staff).call_tool(
                "cancel_storage_entry", {"id": e.pk, "reason": "x"}
            ),
            "requested",
        ),
        (
            "complete",
            lambda e: api_client(staff).post(f"{base}/{e.pk}/complete/", {}),
            lambda e: server_of(staff).call_tool("complete_storage_entry", {"id": e.pk}),
            "approved",
        ),
    ]

    def compare(label, rest_call, tool_call, state):
        rest_entry, tool_entry = twin(state) if state else (None, None)
        rest = effects(lambda: rest_call(rest_entry))
        outcome = {}
        via_tool = effects(lambda: outcome.update(tool_call(tool_entry)))
        assert outcome["isError"] is False, (label, outcome)
        assert via_tool == rest, label
        assert rest[0] and rest[1], f"{label}: the comparison would prove nothing"
        if state:
            rest_entry.refresh_from_db()
            tool_entry.refresh_from_db()
            assert rest_entry.status == tool_entry.status, label

    for case in cases:
        compare(*case)
