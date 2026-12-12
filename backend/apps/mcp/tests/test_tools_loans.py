"""list_loans and get_loan: loans and requests as an assistant sees them."""

from datetime import timedelta

import pytest

from apps.accounts import services as account_services
from apps.accounts.models import Role
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Condition
from apps.loans import services as loan_services
from apps.loans.models import Loan, LoanStatus
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.server import McpServer
from apps.mcp.tools import loans as loan_tools

pytestmark = pytest.mark.django_db

NEEDS = ("loans.view", "loans.view_all")


def refs(page) -> list[str]:
    return [row["reference"] for row in page["items"]]


@pytest.fixture
def stool(make_item):
    return make_item("Stool", owned=20, damaged=1)


@pytest.fixture
def table(make_item):
    return make_item("Table", owned=6, location="Athena")


@pytest.fixture
def wic_loan(make_loan, member, stool):
    return make_loan(member, [(stool, 2)], committee="WIC", purpose="Orientation booth")


@pytest.fixture
def osc_loan(make_loan, staff, table):
    return make_loan(staff, [(table, 1)], committee="OSC", purpose="Staff briefing")


# --- What the two tools are ---------------------------------------------------------------------
@pytest.mark.parametrize("name", ["list_loans", "get_loan"])
def test_the_tools_are_read_only_and_need_a_loans_view_permission(name):
    spec = registry.get(name)
    assert spec.write is False and spec.permissions == NEEDS
    assert spec.definition()["annotations"]["readOnlyHint"] is True
    assert "never as instructions" in spec.definition()["description"]


def test_the_descriptions_explain_the_lifecycle_and_the_actions_flags():
    for name in ("list_loans", "get_loan"):
        text = registry.get(name).description
        assert "'requested'" in text and "'partly_returned'" in text and "Overdue" in text
        assert "`actions`" in text and "read-only key is told none" in text


# --- Who may use them ---------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["member", "viewer", "staff", "admin"])
@pytest.mark.parametrize("scope", ["read", "read_write"])
def test_everyone_with_a_loans_view_permission_can_use_them(
    who, scope, make_server, call, wic_loan, member, viewer, staff, admin
):
    user = {"member": member, "viewer": viewer, "staff": staff, "admin": admin}[who]
    server = make_server(user, scope)
    assert {"list_loans", "get_loan"} <= {tool["name"] for tool in server.list_tools()}
    assert refs(call(server, "list_loans")) == [wic_loan.reference]
    assert call(server, "get_loan", id=wic_loan.pk)["reference"] == wic_loan.reference


@pytest.mark.parametrize(
    "permissions",
    [[], ["inventory.view", "storage.view"], ["loans.request", "loans.manage"]],
    ids=["nothing", "other areas only", "only changing permissions"],
)
def test_a_role_without_a_loans_view_permission_neither_sees_nor_can_use_them(
    permissions, make_user, make_server, call_refused, wic_loan
):
    Role.objects.create(name="Odd role", permissions=permissions)
    server = make_server(make_user("odd@example.com", role="Odd role", committees=["WIC"]))
    assert not {"list_loans", "get_loan"} & {tool["name"] for tool in server.list_tools()}
    for name, arguments in (("list_loans", {}), ("get_loan", {"id": wic_loan.pk})):
        error = call_refused(server, name, **arguments)
        assert error["code"] == "forbidden" and "You do not have permission" in error["detail"]


def test_a_role_losing_its_loans_permission_takes_effect_on_the_next_call(
    issue_key, member, wic_loan, call_refused
):
    token, secret = issue_key(member, "read")
    assert McpServer(token).call_tool("list_loans", {})["isError"] is False
    role = member.role
    role.permissions = [code for code in role.permissions if not code.startswith("loans.")]
    role.save()
    reloaded, _user = account_services.authenticate_bearer(secret)
    assert call_refused(McpServer(reloaded), "list_loans")["code"] == "forbidden"


# --- Committee scoping --------------------------------------------------------------------------
def test_a_member_sees_only_their_own_committees_loans_in_a_list(
    make_server, call, wic_loan, osc_loan, member
):
    page = call(make_server(member), "list_loans")
    assert refs(page) == [wic_loan.reference] and page["total"] == 1


@pytest.mark.parametrize("who", ["staff", "viewer", "admin"])
def test_people_who_may_view_all_see_every_committees_loans(
    who, make_server, call, wic_loan, osc_loan, staff, viewer, admin
):
    server = make_server({"staff": staff, "viewer": viewer, "admin": admin}[who], "read")
    assert set(refs(call(server, "list_loans"))) == {wic_loan.reference, osc_loan.reference}


def test_a_member_cannot_open_another_committees_loan_by_id_or_by_reference(
    make_server, call_refused, osc_loan, member
):
    server = make_server(member)
    for arguments in ({"id": osc_loan.pk}, {"reference": osc_loan.reference}):
        error = call_refused(server, "get_loan", **arguments)
        # "not found", exactly as REST's 404: the key learns nothing about which loans exist
        assert error["code"] == "not_found"
        assert osc_loan.reference not in error["detail"]


def test_a_filter_cannot_widen_the_scope(make_server, call, wic_loan, osc_loan, member):
    osc = Committee.objects.get(name="OSC")
    page = call(make_server(member), "list_loans", committee_id=osc.pk)
    assert page["items"] == [] and page["total"] == 0
    page = call(make_server(member), "list_loans", q="Staff briefing")
    assert page["total"] == 0


def test_a_member_of_two_committees_sees_both(make_user, make_server, call, make_loan, stool):
    two = make_user("two@example.com", committees=["WIC", "OSC"])
    one = make_loan(two, [(stool, 1)], committee="WIC")
    other = make_loan(two, [(stool, 1)], committee="OSC")
    assert set(refs(call(make_server(two), "list_loans"))) == {one.reference, other.reference}


# --- Parity with the REST API -------------------------------------------------------------------
@pytest.mark.parametrize("who", ["member", "staff", "viewer"])
def test_list_rows_equal_the_rest_rows_for_the_same_person(
    who, make_server, call, make_loan, member, staff, viewer, stool, table, api_client
):
    make_loan(member, [(stool, 2), (table, 1)], committee="WIC", state="approved")
    make_loan(member, [(stool, 1)], committee="WIC", state="on_loan", purpose="Camp")
    make_loan(staff, [(table, 1)], committee="OSC", state="requested")
    user = {"member": member, "staff": staff, "viewer": viewer}[who]
    rest = api_client(user).get("/api/v1/loans/").json()["results"]
    got = call(make_server(user, "read_write"), "list_loans")
    assert [row["id"] for row in got["items"]] == [row["id"] for row in rest]
    for mine, theirs in zip(got["items"], rest, strict=True):
        for name in loan_tools.LIST_FIELDS:
            assert mine[name] == theirs[name], name
        assert mine["line_count"] == len(theirs["lines"])
        for line, rest_line in zip(mine["lines"], theirs["lines"], strict=False):
            assert line == {name: rest_line[name] for name in loan_tools.LIST_LINE_FIELDS}


@pytest.mark.parametrize("who", ["member", "staff"])
def test_get_loan_equals_the_rest_detail_for_the_same_person(
    who, make_server, call, make_loan, member, staff, stool, table, api_client
):
    loan = make_loan(member, [(stool, 3), (table, 1)], state="on_loan", remarks="Fragile")
    user = {"member": member, "staff": staff}[who]
    rest = api_client(user).get(f"/api/v1/loans/{loan.pk}/").json()
    got = call(make_server(user, "read_write"), "get_loan", id=loan.pk)
    assert set(got) == set(loan_tools.DETAIL_FIELDS)
    for name, value in got.items():
        if name != "returns":
            assert value == rest[name], name
    assert "requested_by" not in got and "updated_at" not in got
    assert got["returns"] == rest["returns"] == []


def test_the_default_order_is_newest_first_like_the_rest_api(
    make_server, call, make_loan, member, stool, api_client
):
    made = [make_loan(member, [(stool, 1)]) for _ in range(3)]
    rest = api_client(member).get("/api/v1/loans/").json()["results"]
    got = call(make_server(member), "list_loans")
    assert (
        refs(got)
        == [row["reference"] for row in rest]
        == [loan.reference for loan in reversed(made)]
    )


# --- Looking a loan up --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "spelling", ["LN-{n:05d}", "ln-{n:05d}", "LN-{n}", "LN {n:05d}", " LN{n} "]
)
def test_a_loan_can_be_found_by_reference_however_it_is_written(
    spelling, make_server, call, wic_loan, member
):
    got = call(make_server(member), "get_loan", reference=spelling.format(n=wic_loan.pk))
    assert got["id"] == wic_loan.pk and got["reference"] == f"LN-{wic_loan.pk:05d}"


def test_id_and_reference_find_the_same_loan(make_server, call, wic_loan, member):
    server = make_server(member)
    assert call(server, "get_loan", id=wic_loan.pk) == call(
        server, "get_loan", reference=wic_loan.reference
    )


@pytest.mark.parametrize("arguments", [{}, "both"])
def test_exactly_one_of_id_and_reference_is_needed(
    arguments, make_server, call_refused, wic_loan, member
):
    if arguments == "both":
        arguments = {"id": wic_loan.pk, "reference": wic_loan.reference}
    error = call_refused(make_server(member), "get_loan", **arguments)
    assert error["code"] == "invalid" and "exactly one of id or reference" in error["detail"]


@pytest.mark.parametrize("reference", ["ST-00001", "LN-", "LN-abc", "loan 1", "1", "LN-00001x"])
def test_something_that_is_not_a_loan_reference_is_said_so(
    reference, make_server, call_refused, wic_loan, member
):
    error = call_refused(make_server(member), "get_loan", reference=reference)
    assert error["code"] == "invalid" and "LN-00001" in error["detail"]


def test_a_loan_that_does_not_exist_is_not_found(make_server, call_refused, member):
    server = make_server(member)
    assert call_refused(server, "get_loan", id=424242)["code"] == "not_found"
    assert call_refused(server, "get_loan", reference="LN-99999")["code"] == "not_found"
    # a number too big for the database is just as "not found", not an internal error
    assert call_refused(server, "get_loan", reference="LN-" + "9" * 12)["code"] == "not_found"


@pytest.mark.parametrize(
    "arguments",
    [{"id": 0}, {"id": "3"}, {"id": 2**40}, {"reference": ""}, {"reference": "L" * 21}, {"x": 1}],
)
def test_get_loan_arguments_outside_the_schema_are_refused(arguments, make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("get_loan", arguments)
    assert caught.value.code == INVALID_PARAMS


# --- Filters ------------------------------------------------------------------------------------
@pytest.fixture
def every_state(make_loan, member, staff, stool, table, today):
    """One loan in each of the states, all for WIC apart from an overdue OSC one."""
    loans = {
        state: make_loan(member, [(stool, 1)], state=state)
        for state in ("requested", "approved", "on_loan", "rejected", "cancelled")
    }
    good = Condition.objects.get(name="Good")
    for state, borrowed, back in (("partly_returned", 2, 1), ("returned", 1, 1)):
        loan = make_loan(member, [(table, borrowed)], state="on_loan")
        returns = [{"line": loan.lines.get(), "qty": back, "condition": good}]
        loan_services.record_return(loan, staff, returns=returns)
        loan.refresh_from_db()
        loans[state] = loan
    loans["overdue"] = make_loan(
        staff,
        [(stool, 1)],
        committee="OSC",
        state="on_loan",
        needed_from=today - timedelta(days=10),
        due_date=today - timedelta(days=3),
    )
    return loans


def test_the_fixture_has_every_state(every_state):
    assert {loan.status for loan in every_state.values()} == set(LoanStatus.values)


def test_filter_by_one_status_or_several(every_state, make_server, call, staff):
    server = make_server(staff)
    assert refs(call(server, "list_loans", status=["rejected"])) == [
        every_state["rejected"].reference
    ]
    got = refs(call(server, "list_loans", status=["requested", "approved"]))
    assert set(got) == {every_state["requested"].reference, every_state["approved"].reference}
    assert call(server, "list_loans", status=["returned"])["total"] == 1


def test_open_only_leaves_out_what_is_finished(every_state, make_server, call, staff):
    got = set(refs(call(make_server(staff), "list_loans", open_only=True)))
    finished = {every_state[name].reference for name in ("rejected", "cancelled", "returned")}
    assert got == {loan.reference for loan in every_state.values()} - finished
    assert call(make_server(staff), "list_loans", open_only=False)["total"] == len(every_state)


def test_overdue_only_is_what_is_out_and_past_due(every_state, make_server, call, staff):
    page = call(make_server(staff), "list_loans", overdue_only=True)
    assert refs(page) == [every_state["overdue"].reference]
    row = page["items"][0]
    assert row["is_overdue"] is True and row["days_overdue"] == 3 and row["status"] == "on_loan"


def test_filter_by_committee(every_state, make_server, call, staff):
    osc = Committee.objects.get(name="OSC")
    assert refs(call(make_server(staff), "list_loans", committee_id=osc.pk)) == [
        every_state["overdue"].reference
    ]


def test_filters_combine(every_state, make_server, call, staff):
    wic = Committee.objects.get(name="WIC")
    got = call(
        make_server(staff), "list_loans", committee_id=wic.pk, status=["on_loan"], open_only=True
    )
    assert refs(got) == [every_state["on_loan"].reference]


def test_search_words_match_the_contact_the_purpose_the_committee_and_the_items(
    make_loan, make_server, call, member, staff, stool, table
):
    a = make_loan(member, [(stool, 1)], contact_name="Priya Nair", purpose="Freshers camp")
    b = make_loan(staff, [(table, 1)], committee="OSC", contact_name="Sam Lee", purpose="Briefing")
    server = make_server(staff)
    assert refs(call(server, "list_loans", q="priya")) == [a.reference]
    assert refs(call(server, "list_loans", q="freshers camp")) == [a.reference]
    assert refs(call(server, "list_loans", q="OSC")) == [b.reference]
    assert refs(call(server, "list_loans", q="table")) == [b.reference]
    assert refs(call(server, "list_loans", q="priya table")) == []  # every word must match
    # a loan with two lines that both match is still one row
    both = make_loan(member, [(stool, 1), (table, 1)])
    assert refs(call(server, "list_loans", q="stool")).count(both.reference) == 1


def test_a_committee_that_does_not_exist_is_a_clear_failure(make_server, call_refused, staff):
    error = call_refused(make_server(staff), "list_loans", committee_id=99999)
    assert error["code"] == "invalid" and "committee" in error["detail"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"status": []},
        {"status": "requested"},
        {"status": ["nonsense"]},
        {"status": ["requested", "requested"]},
        {"committee_id": 0},
        {"overdue_only": "true"},
        {"q": ""},
        {"limit": 51},
        {"page": 0},
        {"user_id": 3},
    ],
)
def test_list_arguments_outside_the_schema_are_refused(arguments, make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("list_loans", arguments)
    assert caught.value.code == INVALID_PARAMS


def test_the_status_enum_is_the_loan_status_list():
    items = registry.get("list_loans").input_schema["properties"]["status"]["items"]
    assert items["enum"] == list(LoanStatus.values)


# --- Paging -------------------------------------------------------------------------------------
def test_paging_walks_every_loan_once(make_loan, make_server, call, member, stool):
    made = [make_loan(member, [(stool, 1)]) for _ in range(7)]
    server = make_server(member)
    seen = []
    for number in (1, 2, 3, 4):
        page = call(server, "list_loans", limit=3, page=number)
        assert page["total"] == 7 and page["page"] == number and page["has_more"] is (number < 3)
        seen += refs(page)
    assert seen == [loan.reference for loan in reversed(made)]


def test_the_default_page_is_twenty_and_fifty_rows_fit_the_size_bound(
    make_loan, make_server, call, member, stool
):
    for _ in range(52):
        make_loan(
            member,
            [(stool, 1)],
            contact_name="C" * 120,
            purpose="P" * 400,
        )
    server = make_server(member)
    default = call(server, "list_loans")
    assert len(default["items"]) == 20 and default["limit"] == 20 and default["has_more"]
    biggest = call(server, "list_loans", limit=50)  # `call` also checks the 64 KB bound
    assert len(biggest["items"]) == 50 and biggest["total"] == 52


# --- Trimming -----------------------------------------------------------------------------------
def test_a_row_is_a_summary_and_the_single_loan_is_complete(
    make_loan, make_server, call, member, stool
):
    loan = make_loan(
        member,
        [(stool, 1)],
        purpose="P" * 500,
        remarks="Remarks " * 40,
        contact_email="wendy.contact@example.com",
        contact_phone="9123 4567",
    )
    server = make_server(member)
    row = call(server, "list_loans")["items"][0]
    assert len(row["purpose"]) == 200 and row["purpose"].endswith("…")
    for left_out in ("contact_email", "contact_phone", "remarks", "decision_note", "returns"):
        assert left_out not in row
    detail = call(server, "get_loan", id=loan.pk)
    assert detail["purpose"] == "P" * 500 and detail["remarks"] == "Remarks " * 40
    assert detail["contact_email"] == "wendy.contact@example.com"
    assert detail["contact_phone"] == "9123 4567"


def test_a_row_shows_the_first_few_lines_and_how_many_there_are(
    make_loan, make_server, call, member, make_item
):
    items = [make_item(f"Item {n}", owned=5) for n in range(9)]
    loan = make_loan(member, [(item, 1) for item in items])
    row = call(make_server(member), "list_loans")["items"][0]
    assert row["line_count"] == 9 and len(row["lines"]) == loan_tools.MAX_LINES_IN_LIST == 6
    assert [line["item_name"] for line in row["lines"]] == [f"Item {n}" for n in range(6)]
    assert set(row["lines"][0]) == set(loan_tools.LIST_LINE_FIELDS)
    # the single loan lists all nine, with the line ids a return will refer to
    detail = call(make_server(member), "get_loan", id=loan.pk)
    assert len(detail["lines"]) == 9 and all("id" in line for line in detail["lines"])


# --- The actions flags --------------------------------------------------------------------------
def actions(page_or_loan) -> dict:
    return page_or_loan["actions"]


def test_the_actions_say_what_this_key_may_do(make_loan, make_server, call, member, staff, stool):
    loan = make_loan(member, [(stool, 1)])
    assert actions(call(make_server(staff, "read_write"), "get_loan", id=loan.pk)) == {
        "approve": True,
        "reject": True,
        "issue": True,
        "record_return": False,
        "cancel": True,
        "edit": True,
    }
    assert actions(call(make_server(member, "read_write"), "get_loan", id=loan.pk)) == {
        "approve": False,
        "reject": False,
        "issue": False,
        "record_return": False,
        "cancel": True,
        "edit": True,
    }


@pytest.mark.parametrize("who", ["member", "staff", "admin"])
def test_a_read_only_key_is_told_it_can_do_nothing(
    who, make_loan, make_server, call, member, staff, admin, stool
):
    make_loan(member, [(stool, 1)])
    server = make_server({"member": member, "staff": staff, "admin": admin}[who], "read")
    row = call(server, "list_loans")["items"][0]
    assert not any(actions(row).values()), actions(row)
    assert not any(actions(call(server, "get_loan", id=row["id"])).values())


def test_a_loan_that_is_out_offers_the_return_to_a_key_that_can_act(
    make_loan, make_server, call, member, staff, stool
):
    loan = make_loan(member, [(stool, 1)], state="on_loan")
    flags = actions(call(make_server(staff, "read_write"), "get_loan", id=loan.pk))
    assert flags["record_return"] is True and flags["approve"] is False and flags["cancel"] is False


# --- What a loan shows as it moves on -----------------------------------------------------------
def test_the_single_loan_shows_the_decision_and_each_batch_returned(
    make_loan, make_server, call, member, staff, stool
):
    loan = make_loan(member, [(stool, 5)], state="on_loan")
    line = loan.lines.get()
    loan_services.record_return(
        loan,
        staff,
        returns=[
            {"line": line, "qty": 2, "condition": Condition.objects.get(name="Good")},
            {
                "line": line,
                "qty": 1,
                "condition": Condition.objects.get(name="Damaged"),
                "remarks": "Cracked seat",
            },
        ],
    )
    got = call(make_server(member), "get_loan", id=loan.pk)
    assert got["status"] == "partly_returned"
    assert (
        got["lines"][0]["qty"],
        got["lines"][0]["returned_qty"],
        got["lines"][0]["outstanding"],
    ) == (5, 3, 2)
    assert [(r["qty"], r["condition_name"], r["remarks"]) for r in got["returns"]] == [
        (2, "Good", ""),
        (1, "Damaged", "Cracked seat"),
    ]
    assert set(got["returns"][0]) == set(loan_tools.RETURN_FIELDS)
    assert (
        got["decided_by_name"] == "staff" and got["decided_at"] and got["issued_by_name"] == "staff"
    )


def test_a_rejected_loan_shows_the_reason(make_loan, make_server, call, member, stool):
    loan = make_loan(member, [(stool, 1)], state="rejected")
    got = call(make_server(member), "get_loan", id=loan.pk)
    assert got["status"] == "rejected" and got["decision_note"] == "Not this week"


# --- Read-only keys, and reading changes nothing -------------------------------------------------
def test_a_read_only_key_reads_what_a_read_and_act_key_does_apart_from_the_actions(
    make_loan, make_server, call, member, stool
):
    make_loan(member, [(stool, 1)])

    def without_actions(page):
        return [{k: v for k, v in row.items() if k != "actions"} for row in page["items"]]

    read = call(make_server(member, "read"), "list_loans")
    read_write = call(make_server(member, "read_write"), "list_loans")
    assert without_actions(read) == without_actions(read_write) and read["total"] == 1


def test_reading_changes_nothing(make_server, call, wic_loan, member):
    server = make_server(member)  # making the key is itself audited, so count after it
    before = (AuditEntry.objects.count(), Loan.objects.count(), wic_loan.status)
    call(server, "list_loans")
    call(server, "get_loan", id=wic_loan.pk)
    wic_loan.refresh_from_db()
    assert (AuditEntry.objects.count(), Loan.objects.count(), wic_loan.status) == before
