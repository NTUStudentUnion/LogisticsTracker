"""The whole workflow over the real endpoint: a member's assistant asks, staff's assistant decides.

Everything here is a JSON-RPC message POSTed to `/api/mcp` with a bearer key, the way a client
sends it, so the transport, the key, the scope, the tools, the services, the emails and the audit
trail are all exercised together. The rules inside each step are tested in
`test_tools_loan_writes.py` and `test_tools_storage_writes.py`; this proves the steps fit together,
and that two people's assistants stay in their lanes while they do.
"""

from datetime import timedelta

import pytest

from apps.accounts import tokens
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee, Condition, Location
from apps.inventory.models import Item
from apps.loans.models import Loan
from apps.loans.stock import with_stock
from apps.mcp.tests.conftest import LEGACY, legacy, modern
from apps.mcp.tests.helpers import mail
from apps.notifications.models import EmailMessage
from apps.storage.models import StorageEntry

pytestmark = pytest.mark.django_db


class Assistant:
    """One person's assistant: a key, and a way to call tools over HTTP."""

    def __init__(self, mcp, secret: str, name: str) -> None:
        self.mcp, self.secret, self.name = mcp, secret, name
        # what its audit entries carry: the name and the key's display prefix (8 characters)
        self.via = f"MCP: {name} ({tokens.display_prefix(secret)})"
        self._ids = 0

    def tool(self, name: str, /, **arguments) -> dict:
        """Call a tool. The HTTP answer must be a success whatever the tool did: a refusal by a
        rule is a `200` whose result says `isError`, never an HTTP or JSON-RPC error."""
        self._ids += 1
        reply = self.mcp(
            self.secret,
            modern("tools/call", {"name": name, "arguments": arguments}, request_id=self._ids),
        )
        assert reply.status == 200 and "error" not in reply.body, reply.body
        assert reply.body["id"] == self._ids
        return reply.result

    def ok(self, name: str, /, **arguments) -> dict:
        result = self.tool(name, **arguments)
        assert result["isError"] is False, result["content"][0]["text"]
        return result["structuredContent"]

    def refused(self, name: str, /, **arguments) -> dict:
        result = self.tool(name, **arguments)
        assert result["isError"] is True
        return result["structuredContent"]["error"]

    def offered(self) -> set[str]:
        reply = self.mcp(self.secret, modern("tools/list"))
        assert reply.status == 200
        return {tool["name"] for tool in reply.result["tools"]}


@pytest.fixture
def assistants(mcp, issue_key, member, staff):
    """A member's assistant, staff's assistant, and a read-only assistant for the member."""

    def make(user, scope, name):
        return Assistant(mcp, issue_key(user, scope, name)[1], name)

    return {
        "member": make(member, "read_write", "Wendy's assistant"),
        "staff": make(staff, "read_write", "Sam's assistant"),
        "watcher": make(member, "read", "Wendy's read-only assistant"),
    }


@pytest.fixture
def stool(make_item):
    return make_item("Stool", owned=10, damaged=1)  # 9 usable


def stock(item):
    return with_stock(Item.objects.filter(pk=item.pk)).get()


def test_a_loan_from_request_to_final_return(assistants, stool, today, api_client, admin):
    wendy, sam, watcher = assistants["member"], assistants["staff"], assistants["watcher"]

    # --- what each assistant may do -------------------------------------------------------
    assert {"request_loan", "cancel_loan"} <= wendy.offered()
    assert not {"approve_loan", "reject_loan", "issue_loan", "record_loan_return"} & wendy.offered()
    assert not {"request_loan", "approve_loan"} & watcher.offered()  # read only: nothing to change
    assert {"approve_loan", "reject_loan", "issue_loan", "record_loan_return"} <= sam.offered()

    # --- the member's assistant looks around, then asks ----------------------------------
    found = wendy.ok("search_inventory", q="stool")["items"]
    assert [(row["name"], row["available"]) for row in found] == [("Stool", 9)]
    committee = next(c for c in wendy.ok("list_committees")["items"] if c["name"] == "WIC")

    requested = wendy.ok(
        "request_loan",
        committee_id=committee["id"],
        contact_name="Wendy Member",
        contact_email="wendy.contact@example.com",
        purpose="Orientation booth",
        needed_from=(today + timedelta(days=1)).isoformat(),
        due_date=(today + timedelta(days=4)).isoformat(),
        lines=[{"item_id": found[0]["id"], "qty": 4}],
    )
    loan_id, reference = requested["id"], requested["reference"]
    assert requested["status"] == "requested"
    assert Loan.objects.get(pk=loan_id).requested_by.email == "member@example.com"
    assert stock(stool).available == 9  # a request promises nothing

    # her assistant cannot decide its own request (it is not even offered the tool)...
    refusal = wendy.refused("approve_loan", reference=reference)
    assert refusal["code"] == "forbidden" and "your role does not include it" in refusal["detail"]
    # ...and a read-only key cannot even ask
    assert watcher.refused("cancel_loan", id=loan_id)["code"] == "forbidden"
    assert Loan.objects.get(pk=loan_id).status == "requested"

    # --- staff's assistant finds it and decides ------------------------------------------
    waiting = sam.ok("list_loans", open_only=True, status=["requested"])
    assert [row["reference"] for row in waiting["items"]] == [reference]
    assert waiting["items"][0]["actions"]["approve"] is True

    approved = sam.ok("approve_loan", reference=reference, note="Bring your student card")
    assert approved["status"] == "approved" and approved["actions"]["issue"] is True
    assert stock(stool).available == 5  # four are promised

    # the borrower sees the decision from her side
    seen = wendy.ok("get_loan", id=loan_id)
    assert seen["status"] == "approved" and seen["decision_note"] == "Bring your student card"

    # --- hand over, then two batches back, the last one damaged ---------------------------
    on_loan = sam.ok("issue_loan", id=loan_id)
    assert on_loan["status"] == "on_loan" and on_loan["date_out"] == str(today)
    assert (stock(stool).on_loan, stock(stool).in_room) == (4, 5)

    line = on_loan["lines"][0]["id"]
    good = Condition.objects.get(name="Good").pk
    damaged = Condition.objects.get(name="Damaged").pk
    partly = sam.ok(
        "record_loan_return",
        id=loan_id,
        returns=[{"line_id": line, "qty": 3, "condition_id": good}],
    )
    assert partly["status"] == "partly_returned"
    assert partly["lines"][0]["outstanding"] == 1

    final = sam.ok(
        "record_loan_return",
        reference=reference,
        returns=[{"line_id": line, "qty": 1, "condition_id": damaged, "remarks": "Cracked leg"}],
    )
    assert final["status"] == "returned" and final["returned_at"] is not None
    assert [(r["qty"], r["condition_name"]) for r in final["returns"]] == [
        (3, "Good"),
        (1, "Damaged"),
    ]
    assert not any(final["actions"].values())  # nothing more to do with a returned loan
    stool.refresh_from_db()
    assert (stool.owned_qty, stool.damaged_qty) == (10, 2)  # the damaged one is written down
    assert (stock(stool).on_loan, stock(stool).in_room) == (0, 8)

    # a step that is no longer possible is a refusal, not an HTTP error, and changes nothing
    again = sam.refused("issue_loan", id=loan_id)
    assert again["code"] == "wrong_status"
    assert Loan.objects.get(pk=loan_id).status == "returned"

    # --- what the workflow left behind: emails ----------------------------------------------
    assert mail() == sorted(
        [
            ("loan.requested", "staff@example.com"),  # OSC is told of the request
            (
                "loan.requested",
                "admin@example.com",
            ),  # (and so is the administrator, who is OSC too)
            ("loan.request_received", "member@example.com"),
            ("loan.request_received", "wendy.contact@example.com"),
            ("loan.approved", "member@example.com"),
            ("loan.approved", "wendy.contact@example.com"),
            ("loan.issued", "member@example.com"),
            ("loan.issued", "wendy.contact@example.com"),
            ("loan.partly_returned", "member@example.com"),
            ("loan.partly_returned", "wendy.contact@example.com"),
            ("loan.returned", "member@example.com"),
            ("loan.returned", "wendy.contact@example.com"),
            ("loan.return_problem", "staff@example.com"),  # a damaged return warns OSC
            ("loan.return_problem", "admin@example.com"),
        ]
    )
    assert (
        "Bring your student card" in EmailMessage.objects.filter(event="loan.approved")[0].body_text
    )

    # --- ...and the audit trail: each change is tagged with the key that made it ------------
    def trail(action):
        return [(e.actor.email, e.via) for e in AuditEntry.objects.filter(action=action)]

    assert trail("loan.requested") == [("member@example.com", wendy.via)]
    assert trail("loan.approved") == [("staff@example.com", sam.via)]
    assert trail("loan.issued") == [("staff@example.com", sam.via)]
    assert trail("loan.returned") == [("staff@example.com", sam.via)] * 2
    assert trail("item.updated") == [("staff@example.com", sam.via)]  # the damage, written down
    tagged = AuditEntry.objects.exclude(action__startswith="token.").exclude(via="")
    assert tagged.count() == AuditEntry.objects.exclude(action__startswith="token.").count()
    assert {e.via for e in tagged} == {wendy.via, sam.via}

    # the administrator sees the tag in the audit log, through the REST API, as people do
    log = api_client(admin).get("/api/v1/audit/", {"search": sam.via}).json()
    assert log["count"] == 5 and {row["via"] for row in log["results"]} == {sam.via}
    assert {row["action"] for row in log["results"]} == {
        "loan.approved",
        "loan.issued",
        "loan.returned",
        "item.updated",
    }


def test_a_loan_refused_part_way_leaves_the_stock_and_the_record_alone(
    assistants, make_loan, make_user, member, stool
):
    """Staff cannot approve what is not there: the whole step is undone, including the quantity
    change it began with, and the assistant is told why in words it can pass on."""
    rival = make_user("rival@example.com", committees=["ITC"])
    make_loan(member, [(stool, 6)], state="approved")
    second = make_loan(rival, [(stool, 2)], committee="ITC")
    line = second.lines.get()
    sam = assistants["staff"]
    emails_before = EmailMessage.objects.count()

    refusal = sam.refused(
        "approve_loan", id=second.pk, lines=[{"line_id": line.pk, "qty": 5}], note="Please"
    )
    assert refusal["code"] == "insufficient_stock"
    assert "3 available, 5 requested" in refusal["detail"]
    second.refresh_from_db()
    assert second.status == "requested" and second.lines.get().qty == 2
    assert (stock(stool).reserved, EmailMessage.objects.count()) == (6, emails_before)
    assert not AuditEntry.objects.filter(action="loan.approved", entity_id=second.pk).exists()

    # the same assistant carries on with what does fit
    assert sam.ok("approve_loan", id=second.pk)["status"] == "approved"


def test_the_member_cancels_and_a_different_committees_loan_is_out_of_reach(
    assistants, make_loan, member, staff, stool
):
    wendy, sam = assistants["member"], assistants["staff"]
    others = make_loan(staff, [(stool, 1)], committee="OSC")
    own = make_loan(member, [(stool, 1)])

    assert wendy.refused("cancel_loan", id=others.pk)["code"] == "not_found"
    assert wendy.refused("cancel_loan", reference=others.reference)["code"] == "not_found"
    assert Loan.objects.get(pk=others.pk).status == "requested"

    cancelled = wendy.ok("cancel_loan", id=own.pk, reason="The event was called off")
    assert cancelled["status"] == "cancelled"
    assert ("loan.cancelled_by_requester", "staff@example.com") in mail()
    assert [e.via for e in AuditEntry.objects.filter(action="loan.cancelled")] == [wendy.via]
    assert sam.refused("issue_loan", id=own.pk)["code"] == "wrong_status"


def test_the_same_workflow_over_the_older_protocol_revision(
    mcp, issue_key, member, staff, stool, today
):
    """Nothing in a tool differs between protocol eras: a 2025-06-18 client gets the same steps."""
    wendy = issue_key(member, "read_write", "Legacy Wendy")[1]
    sam = issue_key(staff, "read_write", "Legacy Sam")[1]
    headers = {"MCP-Protocol-Version": LEGACY}

    def call(secret, name, **arguments):
        reply = mcp(
            secret, legacy("tools/call", {"name": name, "arguments": arguments}), headers=headers
        )
        assert reply.status == 200 and reply.result["isError"] is False, reply.body
        return reply.result["structuredContent"]

    loan = call(
        wendy,
        "request_loan",
        committee_id=Committee.objects.get(name="WIC").pk,
        contact_name="Wendy",
        needed_from=(today + timedelta(days=1)).isoformat(),
        due_date=(today + timedelta(days=2)).isoformat(),
        lines=[{"item_id": stool.pk, "qty": 2}],
    )
    assert call(sam, "approve_loan", id=loan["id"])["status"] == "approved"
    assert call(sam, "issue_loan", id=loan["id"])["status"] == "on_loan"
    assert {e.via for e in AuditEntry.objects.filter(action__startswith="loan.")} == {
        f"MCP: Legacy Wendy ({tokens.display_prefix(wendy)})",
        f"MCP: Legacy Sam ({tokens.display_prefix(sam)})",
    }


def test_a_storage_request_from_request_to_take_out(
    assistants, today, make_user, admin, api_client
):
    wendy, sam = assistants["member"], assistants["staff"]
    committee = Committee.objects.get(name="WIC").pk
    athena = Location.objects.get(name="Athena").pk

    put_in = wendy.ok(
        "request_storage_entry",
        committee_id=committee,
        direction="put_in",
        name="Folding chair",
        qty=6,
        location_id=athena,
        contact_name="Wendy",
        remove_by=(today + timedelta(days=30)).isoformat(),
    )
    assert put_in["status"] == "requested"
    assert wendy.ok("list_stored_items")["items"] == []  # nothing is stored until it is done

    # the member cannot take a take-out before the chairs are there
    too_soon = wendy.refused(
        "request_storage_entry",
        committee_id=committee,
        direction="took_out",
        name="folding chair",
        qty=1,
        location_id=athena,
        contact_name="Wendy",
    )
    assert too_soon["code"] == "insufficient_stored"

    assert (
        sam.ok("approve_storage_entry", id=put_in["id"], note="Bring a trolley")["status"]
        == "approved"
    )
    assert wendy.ok("list_stored_items")["items"] == []  # agreed, not yet done
    done = sam.ok("complete_storage_entry", reference=put_in["reference"])
    assert done["status"] == "completed" and done["date"] == str(today)
    assert [(r["name"], r["stored_qty"]) for r in wendy.ok("list_stored_items")["items"]] == [
        ("Folding chair", 6)
    ]

    take_out = wendy.ok(
        "request_storage_entry",
        committee_id=committee,
        direction="took_out",
        name="folding CHAIR",
        qty=4,
        location_id=athena,
        contact_name="Wendy",
    )
    assert sam.ok("complete_storage_entry", id=take_out["id"])["status"] == "completed"
    assert [(r["name"], r["stored_qty"]) for r in wendy.ok("list_stored_items")["items"]] == [
        ("Folding chair", 2)
    ]

    # a request she changes her mind about
    third = wendy.ok(
        "request_storage_entry",
        committee_id=committee,
        direction="took_out",
        name="Folding chair",
        qty=1,
        location_id=athena,
        contact_name="Wendy",
    )
    assert wendy.ok("cancel_storage_entry", id=third["id"])["status"] == "cancelled"
    rejected = wendy.ok(
        "request_storage_entry",
        committee_id=committee,
        direction="put_in",
        name="Banner",
        qty=1,
        location_id=athena,
        contact_name="Wendy",
    )
    assert (
        sam.ok("reject_storage_entry", id=rejected["id"], reason="No space")["status"] == "rejected"
    )

    assert [e.via for e in AuditEntry.objects.filter(action="storage.completed")] == [sam.via] * 2
    assert {e.via for e in AuditEntry.objects.filter(action="storage.requested")} == {wendy.via}
    assert StorageEntry.objects.count() == 4  # the refused take-out left no entry
    assert {event for event, _ in mail()} >= {
        "storage.requested",
        "storage.request_received",
        "storage.approved",
        "storage.completed",
        "storage.rejected",
        "storage.cancelled_by_requester",
    }
