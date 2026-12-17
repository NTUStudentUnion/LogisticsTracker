"""What a linked person can do through the bot, end to end through the gateway."""

from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.models import TokenScope
from apps.audit.models import AuditEntry
from apps.catalog.models import Condition
from apps.loans.models import Loan
from apps.mcp.registry import REGISTRY
from apps.notifications.models import EmailMessage
from apps.storage.models import StorageEntry
from apps.telegram import flows, render
from apps.telegram.models import Conversation, Pending, TelegramAccount, TelegramPreference

from .conftest import callbacks, labels, texts

pytestmark = pytest.mark.django_db

MEMBER, STAFF = 111, 222


@pytest.fixture
def member_bot(gateway, member, link):
    """The committee member, linked, read only."""
    link(member, MEMBER, "wendy_m")
    return gateway


@pytest.fixture
def staff_bot(gateway, staff, link):
    """OSC staff, linked with Read and act."""
    link(staff, STAFF, "osc_staff", access=TokenScope.READ_WRITE)
    return gateway


def staff_say(gateway, text):
    return gateway.say(text, uid=STAFF, username="osc_staff")


def staff_tap(gateway, data):
    return gateway.tap(data, uid=STAFF, username="osc_staff")


def confirm_id(actions) -> str:
    (found,) = [c for c in callbacks(actions) if c.startswith("ok:")]
    return found


def decline_id(actions) -> str:
    (found,) = [c for c in callbacks(actions) if c.startswith("no:")]
    return found


def ask_for_contact(form, gateway):
    """Answer a guided request, as a member with one committee, up to the contact question."""
    if form == "loan":
        gateway.tap("w:f:loan")
        pick = next(c for c in callbacks(gateway.say("table")) if c.startswith("w:i:"))
        gateway.tap(pick)
        gateway.tap("w:q:1")
        gateway.tap("w:m:go")
        gateway.say("tomorrow")
        step = gateway.say("+7")
    else:
        gateway.tap("w:f:storage")
        gateway.tap("w:t:put_in")
        gateway.say("Folding chair")
        step = gateway.tap("w:q:5")
        step = gateway.tap(next(c for c in callbacks(step) if c.startswith("w:l:")))
        step = gateway.tap("w:s:")  # no date to take them out again
    assert "contact" in texts(step)[0].lower()
    return step


class TestLookingThingsUp:
    def test_help_matches_what_the_person_may_do(self, member_bot):
        said = texts(member_bot.say("/help"))[0]
        assert "/loans" in said and "/find" in said and "/storage" in said
        assert "/request" not in said and "Read and act" in said

    def test_help_for_someone_who_acts(self, staff_bot):
        said = texts(staff_say(staff_bot, "/help"))[0]
        assert "/request" in said and "Read and act" not in said

    def test_me(self, member_bot, member):
        said = texts(member_bot.say("/me"))[0]
        assert member.email in said and "WIC" in said and "Read only" in said

    def test_loans_shows_only_the_persons_committees(
        self, member_bot, member, staff, make_item, make_loan
    ):
        item = make_item("Stool", owned=10)
        mine = make_loan(member, [(item, 1)], committee="WIC")
        other = make_loan(staff, [(item, 1)], committee="OSC")
        actions = member_bot.say("/loans")
        assert f"v:l:{mine.pk}" in callbacks(actions)
        assert f"v:l:{other.pk}" not in callbacks(actions)
        assert any(mine.reference in label for label in labels(actions))

    def test_an_empty_list_says_so(self, member_bot):
        assert "Nothing here" in texts(member_bot.say("/loans"))[0]

    def test_a_loan_card_and_a_reference_typed_loosely(
        self, member_bot, member, make_item, make_loan
    ):
        loan = make_loan(
            member, [(make_item("Stool", owned=10), 2)], purpose="Orientation <b>camp</b>"
        )
        for typed in (loan.reference, loan.reference.lower(), str(loan.pk)):
            said = texts(member_bot.say(f"/loan {typed}"))[0]
            assert loan.reference in said and "Stool × 2" in said
        assert "&lt;b&gt;camp" in said  # what people typed is escaped, never markup
        assert "@" not in said  # no contact details of anyone in the chat

    def test_somebody_elses_loan_is_not_found_not_forbidden(
        self, member_bot, staff, make_item, make_loan
    ):
        loan = make_loan(staff, [(make_item("Stool", owned=10), 1)], committee="OSC")
        said = texts(member_bot.say(f"/loan {loan.reference}"))[0]
        assert "not found" in said.lower() or "cannot see" in said.lower()
        assert loan.reference not in said or "not found" in said.lower()

    def test_loan_arguments_are_checked(self, member_bot):
        assert "Which loan" in texts(member_bot.say("/loan"))[0]
        assert "Which loan" in texts(member_bot.say("/loan drop table"))[0]

    def test_find_equipment(self, member_bot, make_item):
        make_item("Folding table", owned=4)
        said = texts(member_bot.say("/find table"))[0]
        assert "Folding table" in said and "4 available" in said
        assert "No equipment" in texts(member_bot.say("/find zzzz"))[0]
        assert "What are you looking for" in texts(member_bot.say("/find"))[0]

    def test_storage_and_what_is_stored(self, member_bot, member, make_entry):
        entry = make_entry(member, "Folding chair", 6, state="completed")
        assert "Nothing here" in texts(member_bot.say("/storage"))[0]  # nothing is still open
        assert entry.reference in labels(member_bot.say("/storage all"))[0]
        waiting = make_entry(member, "Table", 1, state="requested")
        assert waiting.reference in labels(member_bot.say("/storage"))[0]
        assert "Folding chair × 6" in texts(member_bot.say("/stored"))[0]
        assert "Folding chair" in texts(member_bot.say(f"/entry {entry.reference}"))[0]
        assert "Nothing is stored" in texts(member_bot.say("/stored nothing-like-this"))[0]

    def test_dashboard(self, member_bot):
        said = texts(member_bot.say("/dashboard"))[0]
        assert "What needs attention" in said and "Loan requests waiting" in said

    def test_unknown_commands_and_plain_text_get_a_pointer(self, member_bot):
        assert "/help" in texts(member_bot.say("/frobnicate"))[0]
        assert "/help" in texts(member_bot.say("how are you"))[0]

    def test_a_person_whose_role_cannot_see_loans_is_told_so(self, gateway, nobody, link):
        link(nobody, 333, "nobody_u")
        said = texts(gateway.say("/loans", uid=333, username="nobody_u"))[0]
        assert "role does not include" in said

    def test_paging(self, member_bot, member, make_item, make_loan):
        item = make_item("Stool", owned=100)
        for _ in range(10):
            make_loan(member, [(item, 1)])
        first = member_bot.say("/loans all")
        assert "p:l:2:all" in callbacks(first)
        second = member_bot.tap("p:l:2:all")
        assert second[0]["method"] == "editMessageText" and second[0]["params"]["message_id"] == 7
        assert "p:l:1:all" in callbacks(second) and "p:l:3:all" not in callbacks(second)

    def test_the_username_is_kept_up_to_date_and_the_person_is_marked_reachable(
        self, member_bot, member
    ):
        TelegramAccount.objects.update(can_message=False)
        member_bot.say("/help", username="wendy_renamed")
        account = TelegramAccount.objects.get()
        assert account.username == "wendy_renamed" and account.can_message is True

    def test_every_button_fits_telegrams_limit(
        self, member_bot, staff_bot, member, staff, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        for actions in (member_bot.say("/loans"), staff_say(staff_bot, f"/loan {loan.reference}")):
            assert all(len(c.encode()) <= 64 for c in callbacks(actions))


class TestReadOnlyCannotChangeAnything:
    def test_a_button_to_approve_is_refused_before_anyone_is_asked(
        self, gateway, staff, link, make_item, make_loan, member
    ):
        link(staff, STAFF, "osc_staff", access=TokenScope.READ)
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        actions = staff_tap(gateway, f"a:l:{loan.pk}:approve")
        assert (
            actions[0]["params"]["show_alert"] is True
            and "Read and act" in actions[0]["params"]["text"]
        )
        assert not Pending.objects.exists()
        loan.refresh_from_db()
        assert loan.status == "requested"

    def test_a_read_only_card_offers_no_buttons_to_act(
        self, gateway, staff, link, make_item, make_loan, member
    ):
        link(staff, STAFF, "osc_staff", access=TokenScope.READ)
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        actions = staff_say(gateway, f"/loan {loan.reference}")
        assert not [c for c in callbacks(actions) if c.startswith("a:")]

    def test_request_needs_read_and_act(self, member_bot):
        assert "Read and act" in texts(member_bot.say("/request"))[0]
        assert "Read and act" in texts(member_bot.tap("w:f:loan"))[0]
        assert not Conversation.objects.exists()

    def test_a_forged_confirmation_does_nothing_for_a_read_only_account(
        self, member_bot, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        Pending.objects.create(
            telegram_id=MEMBER,
            kind="tool",
            payload={"tool": "cancel_loan", "args": {"id": loan.pk}},
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        pending = Pending.objects.get()
        said = texts(member_bot.tap(f"ok:{pending.pk}"))
        loan.refresh_from_db()
        assert loan.status == "requested" and said and "permission" in said[0].lower()


class TestStaffActions:
    def test_approve_asks_first_and_then_does_it_as_the_person(
        self, staff_bot, staff, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        asked = staff_tap(staff_bot, f"a:l:{loan.pk}:approve")
        assert "Approve" in texts(asked)[0] and loan.reference in texts(asked)[0]
        loan.refresh_from_db()
        assert loan.status == "requested"  # a tap on the card changes nothing

        done = staff_tap(staff_bot, confirm_id(asked))
        loan.refresh_from_db()
        assert loan.status == "approved"
        assert texts(done)[0].startswith("✅")
        assert loan.reference in texts(done)[1]
        entry = AuditEntry.objects.filter(action="loan.approved").latest("id")
        assert entry.actor == staff and entry.via == f"Telegram: {STAFF}"
        assert EmailMessage.objects.filter(
            event="loan.approved"
        ).exists()  # the same emails as the site

    def test_a_confirmation_can_be_used_once(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        asked = staff_tap(staff_bot, f"a:l:{loan.pk}:approve")
        staff_tap(staff_bot, confirm_id(asked))
        again = staff_tap(staff_bot, confirm_id(asked))
        assert "expired or was already used" in again[0]["params"]["text"]
        assert AuditEntry.objects.filter(action="loan.approved").count() == 1

    def test_cancel_leaves_things_as_they_were(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        asked = staff_tap(staff_bot, f"a:l:{loan.pk}:approve")
        gone = staff_tap(staff_bot, decline_id(asked))
        assert "Cancelled" in texts(gone)[0]
        loan.refresh_from_db()
        assert loan.status == "requested"
        assert "expired" in staff_tap(staff_bot, confirm_id(asked))[0]["params"]["text"]

    def test_a_confirmation_belongs_to_the_chat_it_was_shown_in(
        self, gateway, staff, link, member, make_item, make_loan, make_user
    ):
        link(staff, STAFF, "osc_staff", access=TokenScope.READ_WRITE)
        other = make_user("osc2@example.com", role="OSC Staff", committees=["OSC"])
        link(other, 333, "osc_two", access=TokenScope.READ_WRITE)
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        asked = staff_tap(gateway, f"a:l:{loan.pk}:approve")
        theirs = gateway.tap(confirm_id(asked), uid=333, username="osc_two")
        loan.refresh_from_db()
        assert (
            loan.status == "requested"
            and "expired or was already used" in theirs[0]["params"]["text"]
        )

    def test_a_confirmation_expires(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
        asked = staff_tap(staff_bot, f"a:l:{loan.pk}:approve")
        with freeze_time(timezone.now() + flows.CONFIRM_LIFETIME + timedelta(seconds=1)):
            late = staff_tap(staff_bot, confirm_id(asked))
        loan.refresh_from_db()
        assert loan.status == "requested" and "expired" in late[0]["params"]["text"]

    def test_only_the_latest_confirmation_works(self, staff_bot, member, make_item, make_loan):
        item = make_item("Stool", owned=10)
        first_loan, second_loan = make_loan(member, [(item, 1)]), make_loan(member, [(item, 1)])
        first = staff_tap(staff_bot, f"a:l:{first_loan.pk}:approve")
        staff_tap(staff_bot, f"a:l:{second_loan.pk}:approve")
        staff_tap(staff_bot, confirm_id(first))
        first_loan.refresh_from_db()
        assert first_loan.status == "requested"

    def test_a_refused_step_says_why_and_leaves_nothing_behind(
        self, staff_bot, staff, member, make_item, make_loan
    ):
        item = make_item("Stool", owned=2)
        loan = make_loan(member, [(item, 2)])
        asked = staff_tap(staff_bot, f"a:l:{loan.pk}:approve")
        make_loan(member, [(item, 2)], state="approved")  # takes the stock meanwhile
        done = staff_tap(staff_bot, confirm_id(asked))
        loan.refresh_from_db()
        assert loan.status == "requested" and texts(done)[0].startswith("✖")

    def test_reject_asks_for_a_reason_then_confirms_it(
        self, staff_bot, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        question = staff_tap(staff_bot, f"a:l:{loan.pk}:reject")
        assert "Why" in texts(question)[0] and Conversation.objects.get().flow == "reason"
        asked = staff_say(staff_bot, "Not   this\nweek")
        assert "“Not this week”" in texts(asked)[0]
        staff_tap(staff_bot, confirm_id(asked))
        loan.refresh_from_db()
        assert loan.status == "rejected" and loan.decision_note == "Not this week"

    def test_a_reason_that_is_too_long_is_asked_again(
        self, staff_bot, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        staff_tap(staff_bot, f"a:l:{loan.pk}:reject")
        assert "too long" in texts(staff_say(staff_bot, "x" * 500))[0]
        assert Conversation.objects.exists()

    def test_cancel_stops_a_question(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        staff_tap(staff_bot, f"a:l:{loan.pk}:reject")
        assert "Stopped" in texts(staff_say(staff_bot, "/cancel"))[0]
        assert not Conversation.objects.exists()
        assert "did not understand" in texts(staff_say(staff_bot, "because"))[0]

    def test_another_command_drops_the_question(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        staff_tap(staff_bot, f"a:l:{loan.pk}:reject")
        staff_say(staff_bot, "/help")
        assert not Conversation.objects.exists()

    def test_hand_over_and_the_return(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 3)], state="approved")
        done = staff_tap(staff_bot, confirm_id(staff_tap(staff_bot, f"a:l:{loan.pk}:issue")))
        loan.refresh_from_db()
        assert loan.status == "on_loan" and "✅" in texts(done)[0]

        line = loan.lines.get()
        step = staff_tap(staff_bot, f"a:l:{loan.pk}:return")
        assert "Which item came back" in texts(step)[0]
        step = staff_tap(staff_bot, f"w:r:{line.pk}")
        assert "How many" in texts(step)[0]
        step = staff_tap(staff_bot, "w:q:2")
        condition_buttons = [c for c in callbacks(step) if c.startswith("w:k:")]
        assert condition_buttons
        step = staff_tap(staff_bot, condition_buttons[0])
        assert "So far" in texts(step)[0] and "w:z:" in callbacks(step)
        asked = staff_tap(staff_bot, "w:z:")
        assert "Record return" in texts(asked)[0]
        staff_tap(staff_bot, confirm_id(asked))
        loan.refresh_from_db()
        assert loan.status == "partly_returned" and loan.lines.get().returned_qty == 2

    def test_a_typed_quantity_works_for_a_return(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 3)], state="on_loan")
        line = loan.lines.get()
        staff_tap(staff_bot, f"a:l:{loan.pk}:return")
        staff_tap(staff_bot, f"w:r:{line.pk}")
        assert "Which item" not in texts(staff_say(staff_bot, "1"))[0]

    def test_one_line_can_come_back_in_two_conditions(
        self, staff_bot, member, make_item, make_loan
    ):
        """3 out: 2 good, then 1 damaged. The tool checks the entries for a line one after the
        other, each against what the earlier ones left, so the form offers the line again with
        what is left, and the whole return goes through."""
        item = make_item("Stool", owned=10)
        loan = make_loan(member, [(item, 3)], state="on_loan")
        line = loan.lines.get()
        good, damaged = Condition.objects.get(name="Good"), Condition.objects.get(name="Damaged")
        staff_tap(staff_bot, f"a:l:{loan.pk}:return")
        staff_tap(staff_bot, f"w:r:{line.pk}")
        staff_tap(staff_bot, "w:q:2")
        step = staff_tap(staff_bot, f"w:k:{good.pk}")
        assert f"w:r:{line.pk}" in callbacks(step)  # one is still to enter
        assert any("(out: 1)" in label for label in labels(step))
        step = staff_tap(staff_bot, f"w:r:{line.pk}")
        assert "Up to 1" in texts(step)[0]
        staff_tap(staff_bot, "w:q:1")
        step = staff_tap(staff_bot, f"w:k:{damaged.pk}")
        assert f"w:r:{line.pk}" not in callbacks(step)  # nothing is left of it
        assert "Stool × 2 (Good)" in texts(step)[0] and "Stool × 1 (Damaged)" in texts(step)[0]
        asked = staff_tap(staff_bot, "w:z:")
        done = staff_tap(staff_bot, confirm_id(asked))
        assert "✅" in texts(done)[0]
        loan.refresh_from_db()
        assert loan.status == "returned" and loan.lines.get().returned_qty == 3
        assert [(r.qty, r.condition.name) for r in line.returns.order_by("id")] == [
            (2, "Good"),
            (1, "Damaged"),
        ]
        item.refresh_from_db()
        assert item.damaged_qty == 1

    def test_a_second_entry_for_a_line_cannot_overshoot_what_is_out(
        self, staff_bot, member, make_item, make_loan
    ):
        """Before, a stale or repeated button let a form hold 2 + 2 of 3 out: the tool refused
        the whole return at Confirm, after the form had been thrown away."""
        loan = make_loan(member, [(make_item("Stool", owned=10), 3)], state="on_loan")
        line = loan.lines.get()
        good = Condition.objects.get(name="Good")
        staff_tap(staff_bot, f"a:l:{loan.pk}:return")
        staff_tap(staff_bot, f"w:r:{line.pk}")
        staff_tap(staff_bot, "w:q:2")
        staff_tap(staff_bot, f"w:k:{good.pk}")
        staff_tap(staff_bot, f"w:r:{line.pk}")
        for overshoot in (lambda: staff_say(staff_bot, "2"), lambda: staff_tap(staff_bot, "w:q:2")):
            refused = overshoot()
            said = texts(refused)[0]
            assert "Only 1 of <b>Stool</b>" in said and "2 of the 3 already entered" in said
            assert "How many" in texts(refused)[1] and "Up to 1" in texts(refused)[1]
            state = Conversation.objects.get().state  # the form is kept, as it was
            assert state["step"] == "qty" and [d["qty"] for d in state["done"]] == [2]
        staff_tap(staff_bot, "w:q:1")
        step = staff_tap(staff_bot, f"w:k:{good.pk}")
        # a repeated button for the line that is now all entered is refused, and nothing is added
        stale = staff_tap(staff_bot, f"w:r:{line.pk}")
        assert "already entered" in stale[0]["params"]["text"]
        assert "Done" in " ".join(labels(stale)) and f"w:r:{line.pk}" not in callbacks(step)
        assert [d["qty"] for d in Conversation.objects.get().state["done"]] == [2, 1]
        done = staff_tap(staff_bot, confirm_id(staff_tap(staff_bot, "w:z:")))
        assert "✅" in texts(done)[0]
        loan.refresh_from_db()
        assert loan.status == "returned" and loan.lines.get().returned_qty == 3

    def test_cancel_a_loan(self, staff_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        staff_tap(staff_bot, confirm_id(staff_tap(staff_bot, f"a:l:{loan.pk}:cancel")))
        loan.refresh_from_db()
        assert loan.status == "cancelled"

    def test_storage_steps(self, staff_bot, member, make_entry):
        entry = make_entry(member, "Folding chair", 6)
        staff_tap(staff_bot, confirm_id(staff_tap(staff_bot, f"a:s:{entry.pk}:approve")))
        entry.refresh_from_db()
        assert entry.status == "approved"
        staff_tap(staff_bot, confirm_id(staff_tap(staff_bot, f"a:s:{entry.pk}:complete")))
        entry.refresh_from_db()
        assert entry.status == "completed"

    def test_storage_reject_needs_a_reason(self, staff_bot, member, make_entry):
        entry = make_entry(member, "Folding chair", 6)
        staff_tap(staff_bot, f"a:s:{entry.pk}:reject")
        staff_tap(staff_bot, confirm_id(staff_say(staff_bot, "No space")))
        entry.refresh_from_db()
        assert entry.status == "rejected"

    def test_buttons_from_an_alert_are_checked_when_pressed(
        self, gateway, member, link, make_item, make_loan
    ):
        """Approve/Reject ride on the notification. Pressing one as someone whose role does not
        allow it (or a stale one) does nothing."""
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        actions = gateway.tap(f"a:l:{loan.pk}:approve")
        assert "not possible" in actions[0]["params"]["text"]
        assert not Pending.objects.exists()

    def test_a_button_for_a_record_that_does_not_exist(self, staff_bot):
        actions = staff_tap(staff_bot, "a:l:999999:approve")
        assert "cannot find" in actions[0]["params"]["text"]

    @pytest.mark.parametrize(
        "data",
        [
            "a:x:1:approve",
            "a:l:abc:approve",
            "a:l:1",
            "ok:abc",
            "ok:",
            "no:99999",
            "p:l:0:all",
            "p:l:x",
            "v:l:x",
            "w:zz:1",
            "zz:1",
            "",
        ],
    )
    def test_nonsense_buttons_are_harmless(self, staff_bot, data, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        before = (Pending.objects.count(), Loan.objects.count(), loan.status)
        response = staff_bot.press(data, uid=STAFF, username="osc_staff")
        # Never a 500, whatever the button says (an empty one is not an update at all: a 400).
        assert response.status_code == (400 if data == "" else 200)
        loan.refresh_from_db()
        assert (Pending.objects.count(), Loan.objects.count(), loan.status) == before
        assert not Pending.objects.filter(consumed_at__isnull=False).exists()
        assert (
            not AuditEntry.objects.filter(action__startswith="loan.")
            .exclude(action="loan.requested")
            .exists()
        )


class TestRequests:
    def test_a_loan_request_from_start_to_finish(self, gateway, member, link, make_item, staff):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        make_item("Folding table", owned=5)
        menu = gateway.say("/request")
        assert "w:f:loan" in callbacks(menu)
        step = gateway.tap("w:f:loan")
        assert "Which equipment" in texts(step)[-1]  # one committee: asked no more than needed
        step = gateway.say("table")
        picks = [c for c in callbacks(step) if c.startswith("w:i:")]
        assert len(picks) == 1
        step = gateway.tap(picks[0])
        assert "How many" in texts(step)[0]
        step = gateway.tap("w:q:2")
        assert "w:m:go" in callbacks(step)
        step = gateway.tap("w:m:go")
        assert "need it from" in texts(step)[0]
        step = gateway.say("tomorrow")
        assert "back" in texts(step)[0]
        due = next(c for c in callbacks(step) if c.startswith("w:d:"))
        step = gateway.tap(due)
        assert "contact" in texts(step)[0].lower() and "w:u:" in callbacks(step)
        step = gateway.tap("w:u:")
        assert "for?" in texts(step)[0]
        summary = gateway.tap("w:s:")
        assert "Folding table × 2" in texts(summary)[0] and "emails" in texts(summary)[0]
        assert not Loan.objects.exists()  # nothing yet
        done = gateway.tap(confirm_id(summary))
        loan = Loan.objects.get()
        assert loan.status == "requested" and loan.committee.name == "WIC"
        assert loan.lines.get().qty == 2 and loan.requested_by == member
        assert loan.reference in texts(done)[1]
        assert AuditEntry.objects.get(action="loan.requested").via == f"Telegram: {MEMBER}"
        assert EmailMessage.objects.filter(
            event="loan.requested"
        ).exists()  # OSC is told, as on the site

    def test_a_search_with_no_match_or_a_bad_quantity_asks_again(
        self, gateway, member, link, make_item
    ):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        make_item("Folding table", owned=5)
        gateway.tap("w:f:loan")
        assert "Nothing available" in texts(gateway.say("zzz"))[0]
        pick = next(c for c in callbacks(gateway.say("table")) if c.startswith("w:i:"))
        gateway.tap(pick)
        assert "Send a number from 1 to 5" in texts(gateway.say("50"))[0]
        assert "Send a number" in texts(gateway.say("lots"))[0]

    def test_bad_dates_are_asked_again(self, gateway, member, link, make_item):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        make_item("Folding table", owned=5)
        gateway.tap("w:f:loan")
        pick = next(c for c in callbacks(gateway.say("table")) if c.startswith("w:i:"))
        gateway.tap(pick)
        gateway.tap("w:q:1")
        gateway.tap("w:m:go")
        assert "could not read" in texts(gateway.say("someday"))[0]
        assert "already passed" in texts(gateway.say("2001-01-01"))[0]
        # A date years away was accepted, then its due-date buttons overflowed `date`: a 500.
        assert "too far ahead" in texts(gateway.say("31/12/9999"))[0]
        assert "too far ahead" in texts(gateway.say("9999-12-31"))[0]
        for forged in ("w:d:99999999999999999999", "w:d:--5", "w:d:3000000"):
            response = gateway.press(forged)
            assert response.status_code == 200, forged
        step = gateway.say("tomorrow")
        assert "back" in texts(step)[0]
        assert all(len(c) < 12 for c in callbacks(step) if c.startswith("w:d:"))

    @pytest.mark.parametrize("form", ["loan", "storage"])
    def test_a_contact_name_the_tool_would_refuse_is_refused_at_the_question(
        self, form, gateway, member, link, make_item
    ):
        """The tools take a contact name of at most 120 characters. The form used to take 300, so
        a long name got as far as Confirm, where the form was already gone and the tool refused."""
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        make_item("Folding table", owned=5)
        ask_for_contact(form, gateway)
        refused = gateway.say("A" * 150)
        assert "too long" in texts(refused)[0] and "120" in texts(refused)[0]
        assert Conversation.objects.get().flow == form and not Pending.objects.exists()
        step = gateway.say("B" * 120)  # the longest the tool takes: accepted, on to the next
        assert "optional" in texts(step)[0]
        summary = gateway.tap("w:s:")
        assert f"Contact: {'B' * 120}" in texts(summary)[0]
        done = gateway.tap(confirm_id(summary))
        assert "✅" in texts(done)[0]
        record = Loan.objects.get() if form == "loan" else StorageEntry.objects.get()
        assert record.contact_name == "B" * 120

    def test_a_storage_name_longer_than_the_tool_allows_is_refused_at_the_question(
        self, gateway, member, link
    ):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        gateway.tap("w:f:storage")
        gateway.tap("w:t:put_in")
        assert "too long" in texts(gateway.say("A" * 150))[0]
        assert Conversation.objects.get().flow == "storage"
        assert "How many" in texts(gateway.say("A" * 120))[0]

    def test_a_manager_is_asked_which_committee(self, staff_bot, make_item):
        make_item("Folding table", owned=5)
        step = staff_tap(staff_bot, "w:f:loan")
        assert "Which committee" in texts(step)[-1]
        chosen = staff_say(staff_bot, "Wic")
        assert "Which equipment" in texts(chosen)[-1]

    def test_a_member_cannot_pick_a_committee_that_is_not_theirs(
        self, gateway, member, make_user, link, seeded
    ):
        two = make_user("two@example.com", committees=["WIC", "OSC"])
        link(two, 444, "two_u", access=TokenScope.READ_WRITE)
        gateway.tap("w:f:loan", uid=444, username="two_u")
        offered = {
            c
            for c in callbacks(gateway.say("x", uid=444, username="two_u"))
            if c.startswith("w:c:")
        }
        assert len(offered) <= 2

    def test_a_storage_request(self, gateway, member, link):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        gateway.say("/request")
        step = gateway.tap("w:f:storage")
        assert "What do you want to do" in texts(step)[-1]
        step = gateway.tap("w:t:put_in")
        assert "called" in texts(step)[0]
        step = gateway.say("Folding chair")
        step = gateway.tap("w:q:5")
        assert "Where" in texts(step)[0]
        place = next(c for c in callbacks(step) if c.startswith("w:l:"))
        step = gateway.tap(place)
        assert "take them out" in texts(step)[0]
        step = gateway.tap("w:s:")
        step = gateway.tap("w:u:")
        summary = gateway.tap("w:s:")
        assert "Folding chair × 5" in texts(summary)[0]
        gateway.tap(confirm_id(summary))
        entry = StorageEntry.objects.get()
        assert (entry.name, entry.qty, entry.direction, entry.status) == (
            "Folding chair",
            5,
            "put_in",
            "requested",
        )

    def test_a_form_that_is_left_alone_is_forgotten(self, gateway, member, link):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        gateway.tap("w:f:loan")
        with freeze_time(timezone.now() + flows.CONVERSATION_LIFETIME + timedelta(seconds=1)):
            assert "did not understand" in texts(gateway.say("table"))[0]
            assert "expired" in gateway.tap("w:q:1")[0]["params"]["text"]


class TestUnlinkingFromTelegram:
    def test_unlink_asks_and_then_ends_the_link(self, member_bot, member):
        asked = member_bot.say("/unlink")
        assert "Disconnect" in texts(asked)[0] and TelegramAccount.objects.exists()
        done = member_bot.tap(confirm_id(asked))
        assert "Disconnected" in texts(done)[0]
        assert not TelegramAccount.objects.exists()
        assert AuditEntry.objects.get(action="telegram.unlinked").actor == member
        # and the chat is a stranger's again
        assert "linked" in texts(member_bot.say("/loans"))[0]

    def test_link_when_already_linked(self, member_bot):
        assert "already linked" in texts(member_bot.say("/link"))[0]


class TestFormsAskNoMoreThanTheToolsTake:
    """A form is deleted when its last answer is given, and only then does the tool check the
    arguments, so a question that allows more than the tool does loses the person's form."""

    TOOLS = {"loan": "request_loan", "storage": "request_storage_entry"}

    def test_every_form_is_listed(self):
        assert set(self.TOOLS) == set(flows.FORMS)

    @pytest.mark.parametrize("form", sorted(flows.FORMS))
    def test_a_text_question_never_allows_more_than_its_argument(self, form):
        schema = REGISTRY[self.TOOLS[form]].input_schema["properties"]
        asked = [field for field in flows.FORMS[form].fields if field.limit is not None]
        assert {field.key for field in asked} >= {"contact_name"}
        for field in asked:
            assert field.limit <= schema[field.key]["maxLength"], field.key

    def test_a_reason_never_allows_more_than_the_tool_takes(self):
        reasons = [step for step in flows.STEPS.values() if step.reason]
        assert reasons
        for step in reasons:
            schema = REGISTRY[step.tool].input_schema["properties"]
            assert schema[step.reason]["maxLength"] >= flows.MAX_TEXT, step.tool


class TestDates:
    def test_the_ways_people_write_a_date(self):
        today = timezone.localdate().replace(year=2026, month=12, day=16)
        cases = {
            "today": today,
            "Tomorrow": today + timedelta(days=1),
            "+3": today + timedelta(days=3),
            "2027-01-05": today.replace(year=2027, month=1, day=5),
            "3 Nov": today.replace(year=2027, month=11, day=3),
            "20 Dec": today.replace(day=20),
            "3 November 2027": today.replace(year=2027, month=11, day=3),
            "20/12": today.replace(day=20),
            "5/1/2027": today.replace(year=2027, month=1, day=5),
        }
        for text, expected in cases.items():
            assert flows.parse_date(text, today) == expected, text
        for bad in ["", "soon", "31 Feb", "99/99", "2026-13-01", "+x", "3 Foo"]:
            assert flows.parse_date(bad, today) is None, bad


class TestPlainWords:
    """Buttons and confirmations say what they do, in the words the people use."""

    @staticmethod
    def loan(committee, **extra):
        row = {
            "reference": "LN-00001",
            "committee_name": committee,
            "status": "on_loan",
            "is_overdue": False,
            "days_overdue": 0,
            "due_date": "2026-12-03",
        }
        return row | extra

    def test_an_overdue_loan_keeps_how_late_it_is_on_its_button(self):
        label = render.loan_button_label(
            self.loan("Chinese Debating Society", is_overdue=True, days_overdue=12)
        )
        assert label.startswith("LN-00001 · ") and label.endswith("· 12 days late")
        assert len(label) <= render.BUTTON_LIMIT

    def test_a_short_committee_name_is_kept_whole(self):
        assert render.loan_button_label(self.loan("Media Committee")) == (
            "LN-00001 · Media Committee · On loan"
        )

    def test_a_long_committee_name_is_shortened_and_the_status_is_not(self):
        label = render.loan_button_label(self.loan("Chinese Debating Society " * 4))
        assert "…" in label and label.endswith("· On loan")
        assert len(label) <= render.BUTTON_LIMIT

    def test_every_label_fits_however_long_the_names_are(self):
        for committee in ["x" * 300, "", "Ab"]:
            for extra in ({}, {"is_overdue": True, "days_overdue": 1234}):
                label = render.loan_button_label(self.loan(committee, **extra))
                assert 0 < len(label) <= render.BUTTON_LIMIT

    def test_approving_shows_the_loan_and_names_the_buttons(
        self, staff_bot, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)], committee="WIC")
        actions = staff_tap(staff_bot, f"a:l:{loan.pk}:approve")
        text = texts(actions)[0]
        assert "• Stool × 1" in text and "Borrower:" in text
        assert "✅ Yes, approve" in labels(actions) and "✖ No, go back" in labels(actions)

    def test_cancelling_a_loan_is_named_as_cancelling_the_loan(
        self, staff_bot, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)], committee="WIC")
        card = staff_say(staff_bot, f"/loan {loan.reference}")
        assert "🚫 Cancel loan" in labels(card)
        confirm = staff_tap(staff_bot, f"a:l:{loan.pk}:cancel")
        assert "✅ Yes, cancel loan" in labels(confirm)


def press_for(actions, label) -> str:
    """The callback of the button shown with this text."""
    for action in actions:
        for row in action["params"].get("reply_markup", {}).get("inline_keyboard", []):
            for button in row:
                if button["text"] == label:
                    return button["callback_data"]
    raise AssertionError(f"no button labelled {label!r}")


class TestReviewChanges:
    """A request is shown whole before it is sent, and one answer can be asked again."""

    @pytest.fixture
    def writer(self, gateway, member, link):
        """The committee member, linked with Read and act: they may make a request."""
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        return gateway

    def test_one_answer_can_be_changed_and_the_rest_are_kept(self, writer, member, make_item):
        make_item("Table", owned=10)
        ask_for_contact("loan", writer)
        writer.say("Ada")
        review = writer.tap("w:s:")  # no purpose: the review
        assert "Ada" in texts(review)[0] and "✏ Contact" in labels(review)
        assert "✏ Committee" not in labels(review)  # one committee: there is nothing to choose
        asked = writer.tap(press_for(review, "✏ Contact"))
        assert "contact" in texts(asked)[0].lower()
        again = writer.say("Grace")
        assert "Grace" in texts(again)[0] and "Ada" not in texts(again)[0]
        sent = writer.tap(press_for(again, "✅ Send request"))  # the review is the confirmation
        assert "Done" in texts(sent)[0]
        assert Loan.objects.get().contact_name == "Grace"

    def test_typing_during_the_review_gets_buttons_not_an_answer(self, writer, member, make_item):
        make_item("Table", owned=10)
        ask_for_contact("loan", writer)
        writer.say("Ada")
        writer.tap("w:s:")  # no purpose: the review
        said = writer.say("Something else")
        assert "Use the buttons" in texts(said)[0]
        assert not Loan.objects.exists()

    def test_declining_at_the_review_sends_nothing_and_ends_the_form(
        self, writer, member, make_item
    ):
        make_item("Table", owned=10)
        ask_for_contact("loan", writer)
        writer.say("Ada")
        review = writer.tap("w:s:")  # no purpose: the review
        gone = writer.tap(press_for(review, "✖ Don't send"))
        assert "Cancelled." in texts(gone)[0]
        assert not Loan.objects.exists()
        assert not Conversation.objects.exists()


class TestStorageAndReferences:
    def test_a_storage_request_opens_with_its_reference(self, member_bot, member, make_entry):
        entry = make_entry(member, "Folding chair", 6)
        card = texts(member_bot.say(f"/storage {entry.reference}"))[0]
        assert "Folding chair × 6" in card and entry.reference in card

    def test_the_full_storage_list_is_called_what_it_is(self, member_bot, member, make_entry):
        make_entry(member, "Table", 1, state="completed")
        assert "All storage requests" in texts(member_bot.say("/storage all"))[0]

    def test_a_loan_reference_typed_on_its_own_opens_the_loan(
        self, member_bot, member, make_item, make_loan
    ):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)])
        said = member_bot.say(loan.reference.lower())
        assert "• Stool × 1" in texts(said)[0]

    def test_a_storage_reference_typed_on_its_own_opens_the_request(
        self, member_bot, member, make_entry
    ):
        entry = make_entry(member, "Folding chair", 6)
        assert "Folding chair × 6" in texts(member_bot.say(entry.reference))[0]

    def test_a_reference_that_is_not_there_is_refused_not_misread(self, member_bot):
        said = texts(member_bot.say("LN-99999"))[0]
        assert said and "did not understand" not in said


class TestHomeScreen:
    """/menu, /help and the home screen's buttons: what a person may do, and a way back."""

    @pytest.fixture
    def writer(self, gateway, member, link):
        link(member, MEMBER, "wendy_m", access=TokenScope.READ_WRITE)
        return gateway

    def test_the_menu_shows_what_this_person_may_use(self, member_bot):
        said = labels(member_bot.say("/menu"))
        assert {"📋 My loans", "📦 Storage", "🔎 Find equipment", "📊 Needs attention"} <= set(said)
        assert "📝 Request" not in said  # read only: asking is not offered

    def test_someone_who_may_act_is_offered_requests(self, writer):
        assert "📝 Request" in labels(writer.say("/menu"))

    def test_help_comes_with_the_same_buttons(self, member_bot):
        assert "📋 My loans" in labels(member_bot.say("/help"))

    def test_a_button_does_what_its_command_does(self, member_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)], committee="WIC")
        listed = member_bot.tap("m:loans")
        assert "Open loans" in texts(listed)[0]
        assert f"v:l:{loan.pk}" in callbacks(listed)

    def test_every_card_and_list_has_a_way_back(self, member_bot, member, make_item, make_loan):
        loan = make_loan(member, [(make_item("Stool", owned=10), 1)], committee="WIC")
        assert "m:home" in callbacks(member_bot.say(f"/loan {loan.reference}"))
        assert "m:home" in callbacks(member_bot.say("/loans"))

    def test_the_way_back_brings_the_menu(self, member_bot):
        assert "m:loans" in callbacks(member_bot.tap("m:home"))

    def test_a_button_that_is_not_known_is_only_answered(self, member_bot):
        assert not texts(member_bot.tap("m:nonsense"))

    def test_a_menu_button_cannot_do_more_than_its_command(self, member_bot):
        assert "Read and act" in texts(member_bot.tap("m:request"))[0]

    def test_how_to_switch_on_read_and_act_is_explained(self, member_bot):
        assert "Profile" in texts(member_bot.tap("m:access"))[0]

    def test_a_message_that_is_not_understood_offers_the_menu(self, member_bot):
        said = member_bot.say("hello there")
        assert "did not understand" in texts(said)[0] and "m:loans" in callbacks(said)


class TestSwitchingAKindOff:
    """A notification's button switches its kind off on Telegram; the reply switches it back on."""

    def test_a_kind_can_be_switched_off_from_its_message_and_back(self, member_bot, member):
        off = member_bot.tap("q:off:loan_reminders")
        assert "Switched off on Telegram" in texts(off)[0]
        assert "q:on:loan_reminders" in callbacks(off)
        assert (
            TelegramPreference.objects.get(user=member, category="loan_reminders").enabled is False
        )
        back = member_bot.tap("q:on:loan_reminders")
        assert "Switched on again" in texts(back)[0]
        assert (
            TelegramPreference.objects.get(user=member, category="loan_reminders").enabled is True
        )

    def test_a_kind_the_person_is_not_offered_cannot_be_switched(self, member_bot, member):
        refused = member_bot.tap("q:off:ops_requests")  # staff only: a member is not offered it
        assert refused[0]["params"]["show_alert"] is True
        assert not TelegramPreference.objects.filter(user=member, category="ops_requests").exists()

    def test_a_switch_that_is_not_known_is_only_answered(self, member_bot):
        assert not texts(member_bot.tap("q:off:nonsense"))


class TestFindNext:
    """`/find` on its own asks what to look for, and the next message is the search."""

    def test_the_next_message_after_a_bare_find_is_the_search(self, member_bot, make_item):
        make_item("Folding table", owned=4)
        assert "What are you looking for" in texts(member_bot.say("/find"))[0]
        said = texts(member_bot.say("table"))[0]
        assert "Folding table" in said and "4 available" in said
        assert not Conversation.objects.exists()  # one answer, then it is over

    def test_a_reference_typed_next_is_searched_as_text(
        self, member_bot, member, make_item, make_loan
    ):
        item = make_item("Folding table", owned=4)
        loan = make_loan(member, [(item, 1)], committee="WIC")
        member_bot.say("/find")
        said = texts(member_bot.say(loan.reference))[
            0
        ]  # typed, it would open the loan without /find
        assert "No equipment matches" in said and loan.reference not in said

    def test_cancel_drops_the_waiting_search(self, member_bot, make_item):
        make_item("Folding table", owned=4)
        member_bot.say("/find")
        assert "Stopped" in texts(member_bot.say("/cancel"))[0]
        said = " ".join(texts(member_bot.say("table")))
        assert "Folding table" not in said

    def test_another_command_drops_the_waiting_search(self, member_bot, make_item):
        make_item("Folding table", owned=4)
        member_bot.say("/find")
        member_bot.say("/help")
        assert "Folding table" not in " ".join(texts(member_bot.say("table")))

    def test_the_find_button_asks_the_same_question(self, member_bot, make_item):
        make_item("Folding table", owned=4)
        assert "What are you looking for" in texts(member_bot.tap("m:find"))[0]
        assert "Folding table" in texts(member_bot.say("table"))[0]

    def test_a_wait_that_has_expired_is_not_a_search(self, member_bot, make_item):
        make_item("Folding table", owned=4)
        member_bot.say("/find")
        Conversation.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        assert "Folding table" not in " ".join(texts(member_bot.say("table")))


class TestArgumentNext:
    """A command that cannot work without an argument, sent without one, waits for the next message;
    the commands that show a list without one do not wait at all."""

    def test_loan_on_its_own_waits_for_its_reference(
        self, member_bot, member, make_item, make_loan
    ):
        item = make_item("Stool", owned=10)
        loan = make_loan(member, [(item, 1)], committee="WIC")
        assert "Which loan" in texts(member_bot.say("/loan"))[0]
        assert loan.reference in " ".join(texts(member_bot.say(loan.reference)))
        assert not Conversation.objects.exists()

    def test_entry_on_its_own_waits_for_its_reference(self, member_bot, member, make_entry):
        entry = make_entry(member, "Folding chair", 6, state="completed")
        assert "Which request" in texts(member_bot.say("/entry"))[0]
        assert entry.reference in " ".join(texts(member_bot.say(entry.reference)))
        assert not Conversation.objects.exists()

    def test_a_wrong_answer_is_refused_once_and_the_wait_is_over(self, member_bot):
        member_bot.say("/loan")
        assert "Which loan" in texts(member_bot.say("drop table"))[0]
        assert not Conversation.objects.exists()

    def test_the_lists_do_not_wait(self, member_bot):
        for command in ("/loans", "/storage", "/stored"):
            member_bot.say(command)
            assert not Conversation.objects.exists(), command
