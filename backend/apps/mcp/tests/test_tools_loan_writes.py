"""The loan steps as tools: request, cancel, approve, reject, hand over and record returns.

Each step calls the same service as the REST API, so these tests prove the parts a tool adds (who
may call it, which loans it can reach, the arguments, the shape of the answer, the audit tag) and
that what the service does is unchanged by the way in: a step done through a tool queues the same
emails and writes the same audit entries as the REST call for it, and a step the service refuses
leaves nothing behind.
"""

from datetime import timedelta

import pytest
from django.db.models import Max

from apps.accounts.models import Role
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Condition
from apps.inventory.models import Item
from apps.loans.models import Loan, LoanReturn, LoanStatus
from apps.loans.stock import with_stock
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.tools import loans as loan_tools
from apps.notifications.models import EmailMessage

pytestmark = pytest.mark.django_db

VIA = "MCP: Test assistant"  # the name `issue_key` gives a key


@pytest.fixture
def stool(make_item):
    """10 owned, 1 damaged: 9 usable."""
    return make_item("Stool", owned=10, damaged=1)


@pytest.fixture
def table(make_item):
    return make_item("Table", owned=6, location="Athena")


@pytest.fixture
def plenty(make_item):
    """Enough stock that several loans in one test never compete for it."""
    return make_item("Banner", owned=100)


@pytest.fixture
def osc_loan(make_loan, staff, table):
    return make_loan(staff, [(table, 1)], committee="OSC", purpose="Staff briefing")


def committee_id(name: str) -> int:
    return Committee.objects.get(name=name).pk


def request_arguments(item, today, **overrides) -> dict:
    """A valid `request_loan` call for WIC, borrowing 4 of `item`, collected tomorrow."""
    return {
        "committee_id": committee_id("WIC"),
        "contact_name": "Wendy Member",
        "contact_email": "wendy.contact@example.com",
        "contact_phone": "9123 4567",
        "purpose": "Orientation booth",
        "needed_from": (today + timedelta(days=1)).isoformat(),
        "due_date": (today + timedelta(days=4)).isoformat(),
        "lines": [{"item_id": item.pk, "qty": 4}],
        **overrides,
    }


def stock(item):
    return with_stock(Item.objects.filter(pk=item.pk)).get()


def mail(event: str | None = None) -> list[tuple[str, str]]:
    """What is queued: (event, recipient), sorted; of one event if given."""
    rows = EmailMessage.objects.all()
    if event:
        rows = rows.filter(event=event)
    return sorted(rows.values_list("event", "to_email"))


def audited(action: str) -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=action).order_by("id"))


class Untouched:
    """Proof that a refused step changed nothing anywhere: loans, their lines, the items, what is
    queued and what is audited. Take it before the call; `assert snapshot == Untouched()` after."""

    def __init__(self) -> None:
        self.state = (
            list(Loan.objects.order_by("pk").values()),
            list(Item.objects.order_by("pk").values("pk", "owned_qty", "damaged_qty")),
            list(
                Loan.objects.order_by("pk").values_list(
                    "lines__pk", "lines__qty", "lines__returned_qty"
                )
            ),
            LoanReturn.objects.count(),
            EmailMessage.objects.count(),
            AuditEntry.objects.exclude(action__startswith="token.").count(),  # not the key's own
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Untouched) and self.state == other.state


# --- What the tools are -------------------------------------------------------------------------
LOAN_WRITES = {
    "request_loan": (("loans.request", "loans.manage"), False),
    "cancel_loan": (("loans.request", "loans.manage"), True),
    "approve_loan": (("loans.manage",), True),
    "reject_loan": (("loans.manage",), True),
    "issue_loan": (("loans.manage",), True),
    "record_loan_return": (("loans.manage",), True),
}


@pytest.mark.parametrize("name", sorted(LOAN_WRITES))
def test_each_loan_step_is_a_write_tool_needing_what_its_rest_action_needs(name):
    spec = registry.get(name)
    permissions, destructive = LOAN_WRITES[name]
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
        return names & set(LOAN_WRITES)

    assert shown(member, "read") == shown(staff, "read") == shown(admin, "read") == set()
    assert shown(member, "read_write") == {"request_loan", "cancel_loan"}
    assert shown(viewer, "read_write") == set()
    assert shown(staff, "read_write") == shown(admin, "read_write") == set(LOAN_WRITES)


# --- request_loan -------------------------------------------------------------------------------
def test_a_member_requests_a_loan_for_their_committee(
    make_server, call, member, staff, stool, today
):
    result = call(
        make_server(member, "read_write"), "request_loan", **request_arguments(stool, today)
    )

    loan = Loan.objects.get()
    assert (result["id"], result["reference"]) == (loan.pk, f"LN-{loan.pk:05d}")
    assert result["status"] == "requested" and result["committee_name"] == "WIC"
    assert result["contact_name"] == "Wendy Member" and result["purpose"] == "Orientation booth"
    assert result["needed_from"] == str(today + timedelta(days=1))
    assert [(line["item_name"], line["qty"]) for line in result["lines"]] == [("Stool", 4)]
    assert loan.requested_by == member
    assert result["actions"] == {  # what this person can do with it next: the same as REST says
        "approve": False,
        "reject": False,
        "issue": False,
        "record_return": False,
        "cancel": True,
        "edit": True,
    }
    assert stock(stool).available == 9  # asking promises nothing


def test_the_answer_to_a_step_is_the_loan_as_get_loan_shows_it(
    make_server, call, member, stool, today
):
    server = make_server(member, "read_write")
    result = call(server, "request_loan", **request_arguments(stool, today))
    assert set(result) == set(loan_tools.DETAIL_FIELDS)
    assert call(server, "get_loan", id=result["id"]) == result


def test_a_request_is_audited_as_the_person_through_the_key_and_emails_who_rest_emails(
    make_server, call, member, staff, stool, today, api_client
):
    call(make_server(member, "read_write"), "request_loan", **request_arguments(stool, today))
    entry = audited("loan.requested")[0]
    assert entry.actor == member and entry.via == VIA
    assert mail() == [
        ("loan.request_received", "member@example.com"),
        ("loan.request_received", "wendy.contact@example.com"),
        ("loan.requested", "staff@example.com"),
    ]

    # ...and that is exactly what the REST API does for the same request
    EmailMessage.objects.all().delete()
    rest = api_client(member).post(
        "/api/v1/loans/",
        {
            **request_arguments(stool, today),
            "committee": committee_id("WIC"),
            "lines": [{"item": stool.pk, "qty": 4}],
        },
        format="json",
    )
    assert rest.status_code == 201, rest.json()
    assert [row[0] for row in mail()] == ["loan.request_received"] * 2 + ["loan.requested"]
    assert audited("loan.requested")[-1].via == ""  # a direct request carries no tag


def test_optional_details_may_be_left_out(make_server, call, member, stool, today):
    arguments = request_arguments(stool, today)
    for name in ("contact_email", "contact_phone", "purpose"):
        del arguments[name]
    result = call(make_server(member, "read_write"), "request_loan", **arguments)
    assert result["contact_email"] == "" and result["purpose"] == ""
    assert mail("loan.request_received") == [("loan.request_received", "member@example.com")]


def test_text_is_trimmed_as_the_rest_api_trims_it(make_server, call, member, stool, today):
    result = call(
        make_server(member, "read_write"),
        "request_loan",
        **request_arguments(stool, today, contact_name="  Wendy  ", purpose="  Booth \n"),
    )
    assert result["contact_name"] == "Wendy" and result["purpose"] == "Booth"


def test_staff_may_request_for_any_committee(make_server, call, staff, stool, today):
    result = call(
        make_server(staff, "read_write"),
        "request_loan",
        **request_arguments(stool, today, committee_id=committee_id("ITC")),
    )
    assert result["committee_name"] == "ITC" and result["status"] == "requested"
    assert result["actions"]["approve"] is True  # staff can go straight on to decide it


def test_a_member_cannot_request_for_another_committee(
    make_server, call_refused, member, stool, today
):
    before = Untouched()
    error = call_refused(
        make_server(member, "read_write"),
        "request_loan",
        **request_arguments(stool, today, committee_id=committee_id("ITC")),
    )
    assert error == {
        "code": "forbidden",
        "detail": "You can only act for your own committees.",
    }
    assert before == Untouched()


def test_a_member_of_two_committees_may_request_for_either(
    make_user, make_server, call, stool, today
):
    two = make_user("two@example.com", committees=["WIC", "ITC"])
    server = make_server(two, "read_write")
    for name in ("WIC", "ITC"):
        arguments = request_arguments(stool, today, committee_id=committee_id(name))
        assert call(server, "request_loan", **arguments)["committee_name"] == name


# What a request can get wrong, as a function of the item so that the ids are real.
REQUEST_PROBLEMS = {
    "due before collection": (
        lambda item: {"due_date": "2000-01-01"},
        "before the collection date",
    ),
    "collection in the past": (
        lambda item: {"needed_from": "2000-01-01", "due_date": "2000-01-02"},
        "collection date cannot be in the past",
    ),
    "unknown committee": (lambda item: {"committee_id": 999999}, "no active committee"),
    "blank contact": (lambda item: {"contact_name": "   "}, "contact_name cannot be blank"),
    "bad email": (lambda item: {"contact_email": "not an address"}, "not a valid email address"),
    "impossible date": (
        lambda item: {"needed_from": "2099-02-31"},
        "2099-02-31 is not a real date",
    ),
    "unknown item": (
        lambda item: {"lines": [{"item_id": 999999, "qty": 1}]},
        "no item with the id 999999",
    ),
    "more than usable": (
        lambda item: {"lines": [{"item_id": item.pk, "qty": 10}]},
        "only have 9 usable",
    ),
    "item twice": (
        lambda item: {"lines": [{"item_id": item.pk, "qty": 1}] * 2},
        "listed twice",
    ),
}


@pytest.mark.parametrize("problem", sorted(REQUEST_PROBLEMS))
def test_a_request_the_service_or_the_arguments_refuse_changes_nothing(
    problem, make_server, call_refused, member, stool, today
):
    overrides, complaint = REQUEST_PROBLEMS[problem]
    before = Untouched()
    error = call_refused(
        make_server(member, "read_write"),
        "request_loan",
        **request_arguments(stool, today, **overrides(stool)),
    )
    assert complaint in error["detail"]
    assert before == Untouched()  # no loan, no email, no audit entry


def test_a_retired_item_and_an_inactive_committee_cannot_be_requested(
    make_server, call_refused, make_user, stool, today
):
    two = make_user("two@example.com", committees=["WIC", "ITC"])
    server = make_server(two, "read_write")
    Item.objects.filter(pk=stool.pk).update(is_active=False)
    assert (
        "no longer available"
        in call_refused(server, "request_loan", **request_arguments(stool, today))["detail"]
    )
    Item.objects.filter(pk=stool.pk).update(is_active=True)
    Committee.objects.filter(name="ITC").update(is_active=False)
    error = call_refused(
        server, "request_loan", **request_arguments(stool, today, committee_id=committee_id("ITC"))
    )
    assert error["code"] == "not_found" and "list_committees" in error["detail"]
    assert Loan.objects.count() == 0


# --- cancel_loan --------------------------------------------------------------------------------
def test_a_member_cancels_their_own_request_and_the_osc_team_is_told(
    make_server, call, make_loan, member, stool
):
    loan = make_loan(member, [(stool, 2)])
    EmailMessage.objects.all().delete()
    result = call(make_server(member, "read_write"), "cancel_loan", id=loan.pk)
    assert result["status"] == "cancelled" and result["actions"]["cancel"] is False
    assert mail() == [("loan.cancelled_by_requester", "staff@example.com")]
    entry = audited("loan.cancelled")[0]
    assert entry.actor == member and entry.via == VIA


def test_staff_cancel_an_approved_loan_with_a_reason_and_the_borrower_is_emailed(
    make_server, call, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 2)], state="approved")
    assert stock(stool).reserved == 2
    EmailMessage.objects.all().delete()
    result = call(
        make_server(staff, "read_write"),
        "cancel_loan",
        reference=loan.reference,
        reason="The event moved",
    )
    assert result["status"] == "cancelled" and result["decision_note"] == "The event moved"
    assert result["decided_by_name"] == staff.display_name
    assert stock(stool).reserved == 0  # the stock is free again
    assert mail() == [("loan.cancelled", "member@example.com")]  # the borrower, by email


def test_a_member_cannot_cancel_another_committees_loan_and_learns_nothing_of_it(
    make_server, call_refused, osc_loan, member
):
    before = Untouched()
    server = make_server(member, "read_write")
    for arguments in ({"id": osc_loan.pk}, {"reference": osc_loan.reference}):
        error = call_refused(server, "cancel_loan", **arguments)
        assert error["code"] == "not_found" and osc_loan.reference not in error["detail"]
    assert before == Untouched()


def test_being_able_to_see_every_loan_is_not_being_able_to_cancel_every_loan(
    make_user, make_server, call, call_refused, osc_loan, make_loan, stool
):
    """Seeing a committee's loan (`loans.view_all`) is not acting for it: only the committee's own
    members, and staff who hold `loans.manage`, may cancel it. The REST API says the same."""
    Role.objects.create(name="Watcher", permissions=["loans.view_all", "loans.request"])
    watcher = make_user("watcher@example.com", role="Watcher", committees=["WIC"])
    server = make_server(watcher, "read_write")
    assert call(server, "get_loan", id=osc_loan.pk)["reference"] == osc_loan.reference
    before = Untouched()
    error = call_refused(server, "cancel_loan", id=osc_loan.pk)
    assert error == {"code": "forbidden", "detail": "You can only act for your own committees."}
    assert before == Untouched()
    own = make_loan(watcher, [(stool, 1)], committee="WIC")
    assert call(server, "cancel_loan", id=own.pk)["status"] == "cancelled"


@pytest.mark.parametrize("state", ["on_loan", "rejected", "cancelled"])
def test_only_a_loan_not_yet_handed_over_can_be_cancelled(
    state, make_server, call_refused, make_loan, member, stool
):
    loan = make_loan(member, [(stool, 1)], state=state)
    before = Untouched()
    error = call_refused(make_server(member, "read_write"), "cancel_loan", id=loan.pk)
    assert error["code"] == "wrong_status" and "not been handed over" in error["detail"]
    assert before == Untouched()


# --- approve_loan -------------------------------------------------------------------------------
def test_staff_approve_a_request_which_reserves_the_stock_and_emails_the_borrower(
    make_server, call, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 4)], contact_email="wendy.contact@example.com")
    EmailMessage.objects.all().delete()
    result = call(make_server(staff, "read_write"), "approve_loan", id=loan.pk, note="Bring ID")

    assert result["status"] == "approved" and result["decision_note"] == "Bring ID"
    assert result["decided_by_name"] == staff.display_name
    assert result["actions"]["issue"] is True and result["actions"]["approve"] is False
    s = stock(stool)
    assert (s.on_loan, s.reserved, s.available) == (0, 4, 5)
    approved = EmailMessage.objects.filter(event="loan.approved")
    assert sorted(approved.values_list("to_email", flat=True)) == [
        "member@example.com",
        "wendy.contact@example.com",
    ]
    assert "Bring ID" in approved.first().body_text
    entry = audited("loan.approved")[0]
    assert entry.actor == staff and entry.via == VIA


def test_the_approver_may_change_a_quantity(make_server, call, make_loan, member, staff, stool):
    loan = make_loan(member, [(stool, 8)])
    line = loan.lines.get()
    result = call(
        make_server(staff, "read_write"),
        "approve_loan",
        reference=loan.reference,
        lines=[{"line_id": line.pk, "qty": 3}],
    )
    assert result["lines"][0]["qty"] == 3 and stock(stool).reserved == 3


def test_approving_more_than_is_available_is_a_conflict_and_the_quantity_edit_is_undone(
    make_server, call_refused, make_loan, make_user, member, staff, stool
):
    other = make_user("other@example.com", committees=["ITC"])
    make_loan(member, [(stool, 6)], state="approved")
    second = make_loan(other, [(stool, 2)], committee="ITC")
    line = second.lines.get()
    before = Untouched()

    # asking for 6 on the line: the service changes the quantity, then finds the stock short
    error = call_refused(
        make_server(staff, "read_write"),
        "approve_loan",
        id=second.pk,
        lines=[{"line_id": line.pk, "qty": 6}],
    )
    assert error["code"] == "insufficient_stock" and "3 available, 6 requested" in error["detail"]
    assert before == Untouched()  # the line is still 2, the loan still requested, nothing sent
    second.refresh_from_db()
    assert second.status == LoanStatus.REQUESTED and second.lines.get().qty == 2


def test_the_wrong_line_for_an_approval_is_refused_whole(
    make_server, call_refused, make_loan, member, staff, stool, table
):
    mine = make_loan(member, [(stool, 2)])
    theirs = make_loan(member, [(table, 1)])
    before = Untouched()
    server = make_server(staff, "read_write")
    error = call_refused(
        server, "approve_loan", id=mine.pk, lines=[{"line_id": theirs.lines.get().pk, "qty": 1}]
    )
    assert error["code"] == "bad_line"
    error = call_refused(
        server,
        "approve_loan",
        id=mine.pk,
        lines=[
            {"line_id": mine.lines.get().pk, "qty": 1},
            {"line_id": mine.lines.get().pk, "qty": 2},
        ],
    )
    assert error["code"] == "duplicate_line"
    assert before == Untouched()


@pytest.mark.parametrize("state", ["approved", "on_loan", "rejected", "cancelled"])
def test_only_a_requested_loan_can_be_approved(
    state, make_server, call_refused, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 1)], state=state)
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "approve_loan", id=loan.pk)
    assert error == {"code": "wrong_status", "detail": "Only requested loans can be approved."}
    assert before == Untouched()


# --- reject_loan --------------------------------------------------------------------------------
def test_staff_reject_a_request_and_the_borrower_is_emailed_the_reason(
    make_server, call, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 2)])
    EmailMessage.objects.all().delete()
    result = call(
        make_server(staff, "read_write"),
        "reject_loan",
        id=loan.pk,
        reason="Not available that week",
    )
    assert result["status"] == "rejected" and result["decision_note"] == "Not available that week"
    assert all("Not available that week" in m.body_text for m in EmailMessage.objects.all())
    assert mail() == [("loan.rejected", "member@example.com")]
    entry = audited("loan.rejected")[0]
    assert entry.via == VIA and entry.changes == {"reason": "Not available that week"}


def test_a_reason_is_required(make_server, call_refused, make_loan, member, staff, stool):
    loan = make_loan(member, [(stool, 1)])
    server = make_server(staff, "read_write")
    before = Untouched()
    for arguments in ({"id": loan.pk}, {"id": loan.pk, "reason": ""}):
        with pytest.raises(ProtocolError) as caught:  # the schema asks for one
            server.call_tool("reject_loan", arguments)
        assert caught.value.code == INVALID_PARAMS
    # a reason of only spaces gets the service's own explanation
    error = call_refused(server, "reject_loan", id=loan.pk, reason="   ")
    assert error["code"] == "reason_required" and "Please give a reason" in error["detail"]
    assert before == Untouched()


def test_only_a_requested_loan_can_be_rejected(
    make_server, call_refused, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 1)], state="approved")
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "reject_loan", id=loan.pk, reason="No")
    assert error["code"] == "wrong_status"
    assert before == Untouched()


# --- issue_loan ---------------------------------------------------------------------------------
def test_staff_hand_over_an_approved_loan(
    make_server, call, make_loan, member, staff, stool, today
):
    loan = make_loan(member, [(stool, 4)], state="approved")
    EmailMessage.objects.all().delete()
    result = call(make_server(staff, "read_write"), "issue_loan", id=loan.pk)

    assert result["status"] == "on_loan" and result["date_out"] == str(today)
    assert result["issued_by_name"] == staff.display_name
    assert result["actions"]["record_return"] is True and result["actions"]["issue"] is False
    s = stock(stool)
    assert (s.on_loan, s.reserved, s.in_room) == (4, 0, 5)
    assert mail("loan.issued") == [("loan.issued", "member@example.com")]
    entry = audited("loan.issued")[0]
    assert entry.actor == staff and entry.via == VIA


def test_a_requested_loan_can_be_handed_over_straight_away_on_a_given_date(
    make_server, call, make_loan, member, staff, stool, today
):
    loan = make_loan(member, [(stool, 2)])
    result = call(
        make_server(staff, "read_write"),
        "issue_loan",
        id=loan.pk,
        date_out=(today - timedelta(days=1)).isoformat(),
    )
    assert result["status"] == "on_loan" and result["date_out"] == str(today - timedelta(days=1))
    assert result["decided_by_name"] == staff.display_name  # handing over also decided it


def test_the_date_it_was_handed_over_cannot_be_in_the_future(
    make_server, call_refused, make_loan, member, staff, stool, today
):
    loan = make_loan(member, [(stool, 1)], state="approved")
    before = Untouched()
    error = call_refused(
        make_server(staff, "read_write"),
        "issue_loan",
        id=loan.pk,
        date_out=(today + timedelta(days=1)).isoformat(),
    )
    assert error["code"] == "bad_dates"
    assert before == Untouched()


def test_a_hand_over_without_the_stock_is_a_conflict_that_changes_nothing(
    make_server, call_refused, make_loan, member, staff, stool, table
):
    loan = make_loan(member, [(stool, 5)])
    Item.objects.filter(pk=stool.pk).update(owned_qty=3)  # the store room lost some stools
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "issue_loan", id=loan.pk)
    assert error["code"] == "insufficient_stock"
    assert before == Untouched()


@pytest.mark.parametrize("state", ["on_loan", "rejected", "cancelled"])
def test_only_a_loan_not_yet_handed_over_can_be_handed_over(
    state, make_server, call_refused, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 1)], state=state)
    before = Untouched()
    error = call_refused(make_server(staff, "read_write"), "issue_loan", id=loan.pk)
    assert error["code"] == "wrong_status"
    assert before == Untouched()


# --- record_loan_return -------------------------------------------------------------------------
@pytest.fixture
def out_loan(make_loan, member, stool, table):
    """A loan on loan: 4 stools and 2 tables."""
    return make_loan(member, [(stool, 4), (table, 2)], state="on_loan")


def lines_of(loan) -> dict[str, int]:
    return {line.item.name: line.pk for line in loan.lines.select_related("item")}


def good() -> int:
    return Condition.objects.get(name="Good").pk


def test_a_partial_return_then_the_final_one(
    make_server, call, out_loan, staff, stool, table, today
):
    server = make_server(staff, "read_write")
    lines = lines_of(out_loan)
    EmailMessage.objects.all().delete()

    first = call(
        server,
        "record_loan_return",
        id=out_loan.pk,
        returns=[{"line_id": lines["Stool"], "qty": 4, "condition_id": good()}],
    )
    assert first["status"] == "partly_returned" and first["returned_at"] is None
    assert [(r["item_name"], r["qty"], r["condition_name"]) for r in first["returns"]] == [
        ("Stool", 4, "Good")
    ]
    assert first["returns"][0]["recorded_by_name"] == staff.display_name
    assert mail() == [("loan.partly_returned", "member@example.com")]
    assert stock(stool).on_loan == 0 and stock(table).on_loan == 2

    EmailMessage.objects.all().delete()
    last = call(
        server,
        "record_loan_return",
        reference=out_loan.reference,
        returns=[
            {
                "line_id": lines["Table"],
                "qty": 2,
                "condition_id": good(),
                "date": (today - timedelta(days=1)).isoformat(),
                "remarks": "Wiped down",
            }
        ],
    )
    assert last["status"] == "returned" and last["returned_at"] is not None
    assert last["actions"]["record_return"] is False
    table_return = next(r for r in last["returns"] if r["item_name"] == "Table")
    assert table_return["remarks"] == "Wiped down"
    assert table_return["date"] == str(today - timedelta(days=1))
    assert mail() == [("loan.returned", "member@example.com")]
    assert [entry.via for entry in audited("loan.returned")] == [VIA, VIA]


def test_a_damaged_and_a_lost_return_change_what_the_union_owns_and_warn_osc(
    make_server, call, out_loan, staff, stool, table
):
    lines = lines_of(out_loan)
    EmailMessage.objects.all().delete()
    call(
        make_server(staff, "read_write"),
        "record_loan_return",
        id=out_loan.pk,
        returns=[
            {
                "line_id": lines["Stool"],
                "qty": 1,
                "condition_id": Condition.objects.get(name="Damaged").pk,
            },
            {
                "line_id": lines["Stool"],
                "qty": 1,
                "condition_id": Condition.objects.get(name="Lost").pk,
            },
            {"line_id": lines["Stool"], "qty": 2, "condition_id": good()},
        ],
    )
    stool.refresh_from_db()
    assert (stool.owned_qty, stool.damaged_qty) == (9, 2)  # one more damaged, one written off
    assert mail("loan.return_problem") == [("loan.return_problem", "staff@example.com")]
    # the service also audits the item's change, and that carries the tag as well
    changes = audited("item.updated")
    assert len(changes) == 2 and all(entry.via == VIA for entry in changes)


def test_a_batch_with_one_bad_entry_records_none_of_it(
    make_server, call_refused, out_loan, staff, stool, table
):
    lines = lines_of(out_loan)
    before = Untouched()
    error = call_refused(
        make_server(staff, "read_write"),
        "record_loan_return",
        id=out_loan.pk,
        returns=[
            {
                "line_id": lines["Stool"],
                "qty": 1,
                "condition_id": Condition.objects.get(name="Damaged").pk,
            },
            {"line_id": lines["Table"], "qty": 3, "condition_id": good()},  # only 2 are out
        ],
    )
    assert error["code"] == "too_many_returned" and "Only 2 Table are still out" in error["detail"]
    assert before == Untouched()  # the first entry, and the damage it added, are undone
    stool.refresh_from_db()
    assert stool.damaged_qty == 1


def test_a_line_or_condition_that_is_not_there_is_refused_without_naming_other_loans(
    make_server, call_refused, out_loan, make_loan, member, staff, plenty
):
    other = make_loan(member, [(plenty, 1)], state="on_loan")
    server = make_server(staff, "read_write")
    before = Untouched()
    error = call_refused(
        server,
        "record_loan_return",
        id=out_loan.pk,
        returns=[{"line_id": other.lines.get().pk, "qty": 1, "condition_id": good()}],
    )
    assert error["code"] == "bad_line" and "Banner" not in error["detail"]
    error = call_refused(
        server,
        "record_loan_return",
        id=out_loan.pk,
        returns=[{"line_id": out_loan.lines.first().pk, "qty": 1, "condition_id": 999999}],
    )
    assert error["code"] == "not_found" and "list_conditions" in error["detail"]
    assert before == Untouched()


def test_a_condition_no_longer_in_use_is_refused(make_server, call_refused, out_loan, staff):
    Condition.objects.filter(name="Good").update(is_active=False)
    before = Untouched()
    error = call_refused(
        make_server(staff, "read_write"),
        "record_loan_return",
        id=out_loan.pk,
        returns=[{"line_id": out_loan.lines.first().pk, "qty": 1, "condition_id": good()}],
    )
    assert error["code"] == "bad_condition"
    assert before == Untouched()


@pytest.mark.parametrize("state", ["requested", "approved", "rejected", "cancelled"])
def test_only_a_loan_that_is_out_can_have_returns_recorded(
    state, make_server, call_refused, make_loan, member, staff, stool
):
    loan = make_loan(member, [(stool, 1)], state=state)
    before = Untouched()
    error = call_refused(
        make_server(staff, "read_write"),
        "record_loan_return",
        id=loan.pk,
        returns=[{"line_id": loan.lines.get().pk, "qty": 1, "condition_id": good()}],
    )
    assert error["code"] == "wrong_status" and "out on loan" in error["detail"]
    assert before == Untouched()


# --- Who may use the steps ----------------------------------------------------------------------
def arguments_for(name: str, loan, item, today) -> dict:
    line = loan.lines.first()
    return {
        "request_loan": request_arguments(item, today),
        "cancel_loan": {"id": loan.pk},
        "approve_loan": {"id": loan.pk},
        "reject_loan": {"id": loan.pk, "reason": "No"},
        "issue_loan": {"id": loan.pk},
        "record_loan_return": {
            "id": loan.pk,
            "returns": [{"line_id": line.pk, "qty": 1, "condition_id": good()}],
        },
    }[name]


@pytest.mark.parametrize("name", sorted(LOAN_WRITES))
def test_a_read_only_key_is_refused_every_step_even_with_a_valid_request(
    name, make_server, call_refused, make_loan, member, admin, stool, today
):
    loan = make_loan(member, [(stool, 1)])
    before = Untouched()
    error = call_refused(
        make_server(admin, "read"), name, **arguments_for(name, loan, stool, today)
    )
    assert error["code"] == "forbidden" and "read only" in error["detail"]
    assert before == Untouched()


@pytest.mark.parametrize(
    "name", ["approve_loan", "reject_loan", "issue_loan", "record_loan_return"]
)
@pytest.mark.parametrize("who", ["member", "viewer"])
def test_the_staff_steps_are_refused_to_a_role_without_loans_manage(
    name, who, make_server, call_refused, make_loan, member, viewer, stool, today
):
    loan = make_loan(
        member, [(stool, 1)], state="on_loan" if name == "record_loan_return" else "requested"
    )
    user = {"member": member, "viewer": viewer}[who]
    before = Untouched()
    error = call_refused(
        make_server(user, "read_write"), name, **arguments_for(name, loan, stool, today)
    )
    assert error["code"] == "forbidden" and "your role does not include it" in error["detail"]
    assert before == Untouched()


@pytest.mark.parametrize("name", ["request_loan", "cancel_loan"])
def test_a_viewer_cannot_request_or_cancel(
    name, make_server, call_refused, make_loan, member, viewer, stool, today
):
    loan = make_loan(member, [(stool, 1)])
    before = Untouched()
    error = call_refused(
        make_server(viewer, "read_write"), name, **arguments_for(name, loan, stool, today)
    )
    assert error["code"] == "forbidden" and "your role does not include it" in error["detail"]
    assert before == Untouched()


def test_losing_loans_manage_takes_effect_on_the_next_call(
    issue_key, call_refused, make_loan, member, staff, stool
):
    from apps.accounts import services as account_services
    from apps.mcp.server import McpServer

    loan = make_loan(member, [(stool, 1)])
    _token, secret = issue_key(staff, "read_write")
    role = staff.role
    role.permissions = [code for code in role.permissions if code != "loans.manage"]
    role.save()
    reloaded, _user = account_services.authenticate_bearer(secret)
    before = Untouched()
    assert call_refused(McpServer(reloaded), "approve_loan", id=loan.pk)["code"] == "forbidden"
    assert before == Untouched()


# --- The shape of what is accepted --------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("request_loan", {"surprise": 1}),
        ("request_loan", {"lines": []}),
        ("request_loan", {"lines": [{"item_id": 1, "qty": 0}]}),
        ("request_loan", {"lines": [{"item_id": 1, "qty": 100001}]}),
        ("request_loan", {"lines": [{"item_id": 1, "qty": 1, "note": "x"}]}),
        ("request_loan", {"lines": [{"item_id": 1, "qty": 1}] * 31}),
        ("request_loan", {"needed_from": "tomorrow"}),
        ("request_loan", {"needed_from": "2026-1-5"}),
        ("request_loan", {"contact_name": ""}),
        ("request_loan", {"contact_name": "x" * 121}),
        ("request_loan", {"contact_phone": "9" * 41}),
        ("request_loan", {"purpose": "x" * 2001}),
        ("request_loan", {"contact_email": "a" * 255}),
        ("request_loan", {"committee_id": 0}),
        ("cancel_loan", {"surprise": 1}),
        ("cancel_loan", {"reason": "x" * 1001}),
        ("approve_loan", {"lines": []}),
        ("approve_loan", {"lines": [{"line_id": 1}]}),
        ("approve_loan", {"lines": [{"line_id": 1, "qty": 0}]}),
        ("issue_loan", {"date_out": "yesterday"}),
        ("record_loan_return", {"returns": []}),
        ("record_loan_return", {"returns": [{"line_id": 1, "qty": 1}]}),
        ("record_loan_return", {"returns": [{"line_id": 1, "qty": 1, "condition_id": 1}] * 31}),
        (
            "record_loan_return",
            {"returns": [{"line_id": 1, "qty": 1, "condition_id": 1, "remarks": "x" * 241}]},
        ),
    ],
)
def test_arguments_outside_the_schema_are_invalid_params_and_nothing_runs(
    name, bad, make_server, make_loan, member, admin, stool, today
):
    loan = make_loan(member, [(stool, 1)])
    arguments = {**arguments_for(name, loan, stool, today), **bad}
    before = Untouched()
    with pytest.raises(ProtocolError) as caught:
        make_server(admin, "read_write").call_tool(name, arguments)
    assert caught.value.code == INVALID_PARAMS
    assert before == Untouched()


@pytest.mark.parametrize("name", ["cancel_loan", "approve_loan", "reject_loan", "issue_loan"])
def test_a_step_needs_the_loan_named_by_exactly_one_of_id_and_reference(
    name, make_server, call_refused, make_loan, member, admin, stool, today
):
    loan = make_loan(member, [(stool, 1)])
    server = make_server(admin, "read_write")
    extra = {"reason": "No"} if name == "reject_loan" else {}
    before = Untouched()
    for given in ({}, {"id": loan.pk, "reference": loan.reference}):
        error = call_refused(server, name, **given, **extra)
        assert error["code"] == "invalid" and "exactly one of id or reference" in error["detail"]
    assert call_refused(server, name, id=999999, **extra)["code"] == "not_found"
    assert before == Untouched()


def test_the_limits_match_the_rest_serializers(make_server):
    """A tool never allows a longer name than the REST API does (it reads the limits from it)."""
    properties = registry.get("request_loan").input_schema["properties"]
    assert properties["contact_name"]["maxLength"] == 120
    assert properties["contact_phone"]["maxLength"] == 40
    returns = registry.get("record_loan_return").input_schema["properties"]["returns"]
    assert returns["items"]["properties"]["remarks"]["maxLength"] == 240


# --- The same effects as the REST API -----------------------------------------------------------
def effects(act) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Run `act()` and report what it queued (event, recipient, category) and audited (actions)."""
    mail_mark = EmailMessage.objects.aggregate(m=Max("id"))["m"] or 0
    audit_mark = AuditEntry.objects.aggregate(m=Max("id"))["m"] or 0
    act()
    queued = sorted(
        EmailMessage.objects.filter(id__gt=mail_mark).values_list("event", "to_email", "category")
    )
    audit_actions = sorted(
        AuditEntry.objects.filter(id__gt=audit_mark)
        .exclude(action__startswith="token.")  # a key made on the way is not part of the step
        .values_list("action", flat=True)
    )
    return queued, audit_actions


def test_every_step_queues_the_emails_and_audit_entries_the_rest_api_does(
    make_server, make_loan, api_client, member, staff, plenty, today
):
    """Do each step to one loan through REST and to an identical one through the tool, and compare
    what each left behind. Plenty of stock, so the two loans never compete for it."""
    good_id = good()
    damaged = Condition.objects.get(name="Damaged").pk

    def server_of(user):
        return make_server(user, "read_write")

    def twin(state):
        return make_loan(member, [(plenty, 2)], state=state), make_loan(
            member, [(plenty, 2)], state=state
        )

    cases = []  # (label, REST call, tool call), each given a loan of its own
    cases.append(
        (
            "request",
            lambda _: api_client(member).post(
                "/api/v1/loans/",
                {
                    "committee": committee_id("WIC"),
                    "contact_name": "Wendy",
                    "contact_email": "wendy.contact@example.com",
                    "needed_from": str(today + timedelta(days=1)),
                    "due_date": str(today + timedelta(days=2)),
                    "lines": [{"item": plenty.pk, "qty": 2}],
                },
                format="json",
            ),
            lambda _: server_of(member).call_tool(
                "request_loan",
                request_arguments(
                    plenty,
                    today,
                    contact_name="Wendy",
                    due_date=(today + timedelta(days=2)).isoformat(),
                    lines=[{"item_id": plenty.pk, "qty": 2}],
                    purpose="",
                ),
            ),
            None,
        )
    )
    cases += [
        (
            "approve",
            lambda loan: api_client(staff).post(
                f"/api/v1/loans/{loan.pk}/approve/", {"note": "Ok"}
            ),
            lambda loan: server_of(staff).call_tool("approve_loan", {"id": loan.pk, "note": "Ok"}),
            "requested",
        ),
        (
            "reject",
            lambda loan: api_client(staff).post(f"/api/v1/loans/{loan.pk}/reject/", {"note": "No"}),
            lambda loan: server_of(staff).call_tool("reject_loan", {"id": loan.pk, "reason": "No"}),
            "requested",
        ),
        (
            "cancel as the borrower",
            lambda loan: api_client(member).post(f"/api/v1/loans/{loan.pk}/cancel/", {}),
            lambda loan: server_of(member).call_tool("cancel_loan", {"id": loan.pk}),
            "approved",
        ),
        (
            "cancel as staff",
            lambda loan: api_client(staff).post(f"/api/v1/loans/{loan.pk}/cancel/", {"note": "x"}),
            lambda loan: server_of(staff).call_tool("cancel_loan", {"id": loan.pk, "reason": "x"}),
            "requested",
        ),
        (
            "issue",
            lambda loan: api_client(staff).post(f"/api/v1/loans/{loan.pk}/issue/", {}),
            lambda loan: server_of(staff).call_tool("issue_loan", {"id": loan.pk}),
            "approved",
        ),
        (
            "partial return",
            lambda loan: api_client(staff).post(
                f"/api/v1/loans/{loan.pk}/returns/",
                {"returns": [{"line": loan.lines.get().pk, "qty": 1, "condition": good_id}]},
                format="json",
            ),
            lambda loan: server_of(staff).call_tool(
                "record_loan_return",
                {
                    "id": loan.pk,
                    "returns": [
                        {"line_id": loan.lines.get().pk, "qty": 1, "condition_id": good_id}
                    ],
                },
            ),
            "on_loan",
        ),
        (
            "final return with damage",
            lambda loan: api_client(staff).post(
                f"/api/v1/loans/{loan.pk}/returns/",
                {"returns": [{"line": loan.lines.get().pk, "qty": 2, "condition": damaged}]},
                format="json",
            ),
            lambda loan: server_of(staff).call_tool(
                "record_loan_return",
                {
                    "id": loan.pk,
                    "returns": [
                        {"line_id": loan.lines.get().pk, "qty": 2, "condition_id": damaged}
                    ],
                },
            ),
            "on_loan",
        ),
    ]

    def compare(label, rest_call, tool_call, state):
        rest_loan, tool_loan = twin(state) if state else (None, None)
        rest = effects(lambda: rest_call(rest_loan))
        outcome = {}
        via_tool = effects(lambda: outcome.update(tool_call(tool_loan)))
        assert outcome["isError"] is False, (label, outcome)
        assert via_tool == rest, label
        assert rest[0] and rest[1], f"{label}: the comparison would prove nothing"
        # the REST and the tool call both leave their loans in the same state
        if state:
            rest_loan.refresh_from_db()
            tool_loan.refresh_from_db()
            assert rest_loan.status == tool_loan.status, label

    for case in cases:
        compare(*case)
