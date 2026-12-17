"""Telegram copies of notifications: who gets them, what they say, and what they leave out."""

from unittest import mock

import pytest
import responses
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.notifications import service
from apps.notifications.content import EmailContent
from apps.notifications.jobs import JobsReport
from apps.notifications.models import EmailMessage, NotificationPreference
from apps.telegram import notify
from apps.telegram.models import TelegramMessage, TelegramPreference

from .conftest import BOT_TOKEN

pytestmark = pytest.mark.django_db


def content(**extra):
    base = {
        "subject": "Loan LN-00001 is due back soon",
        "heading": "Due soon",
        "paragraphs": ["Please return the items by Friday."],
        "details": [("Reference", "LN-00001"), ("Committee", "WIC")],
        "action_label": "View your loan",
        "action_url": "https://logistics.example.org/loans/1",
    }
    return EmailContent(**{**base, **extra})


def send_to(user, category="loan_reminders", event="loan.due_soon", **extra):
    return service.send(category, service.recipients_for(user), content(), event=event, **extra)


class TestWhoGetsOne:
    def test_a_linked_person_gets_the_email_and_the_telegram_copy(self, member, link):
        link(member, 111)
        send_to(member)
        assert EmailMessage.objects.filter(to_email=member.email).count() == 1
        copy = TelegramMessage.objects.get()
        assert (copy.chat_id, copy.category, copy.event) == (111, "loan_reminders", "loan.due_soon")

    def test_an_unlinked_person_gets_only_the_email(self, member):
        send_to(member)
        assert not TelegramMessage.objects.exists()

    def test_a_category_switched_off_on_telegram_is_not_sent_there(self, member, link):
        link(member, 111)
        TelegramPreference.objects.create(user=member, category="loan_reminders", enabled=False)
        send_to(member)
        assert not TelegramMessage.objects.exists()
        assert EmailMessage.objects.count() == 1

    def test_the_two_channels_are_chosen_separately(self, member, link):
        link(member, 111)
        NotificationPreference.objects.create(user=member, category="loan_reminders", enabled=False)
        send_to(member)
        assert not EmailMessage.objects.exists()
        assert TelegramMessage.objects.count() == 1

    def test_a_category_the_person_may_not_have_is_not_sent(self, member, link):
        link(member, 111)
        send_to(member, category="ops_requests", event="loan.requested")
        assert not TelegramMessage.objects.exists()

    def test_staff_get_the_operations_categories(self, staff, link):
        link(staff, 222)
        service.send(
            "ops_requests",
            service.ops_recipients(),
            content(),
            event="loan.requested",
            related=("loan", 7),
        )
        assert TelegramMessage.objects.get().chat_id == 222

    def test_someone_who_cannot_be_messaged_is_skipped(self, member, link):
        account = link(member, 111)
        account.can_message = False
        account.save()
        send_to(member)
        assert not TelegramMessage.objects.exists()

    def test_an_inactive_person_is_skipped(self, member, link):
        link(member, 111)
        member.is_active = False
        member.save()
        assert (
            notify.mirror(
                "loan_reminders",
                [service.Recipient(email=member.email, user=member)],
                content(),
                event="loan.due_soon",
            )
            == 0
        )

    def test_a_transactional_email_is_not_mirrored(self, member, link):
        link(member, 111)
        service.send(None, service.recipients_for(member), content(), event="account.invited")
        assert not TelegramMessage.objects.exists()

    def test_nothing_while_the_bot_is_off(self, member, link, settings):
        link(member, 111)
        settings.TELEGRAM_ENABLED = False
        send_to(member)
        assert not TelegramMessage.objects.exists()
        assert EmailMessage.objects.count() == 1

    def test_a_reminder_with_a_dedupe_key_is_queued_once(self, member, link):
        link(member, 111)
        send_to(member, dedupe_key="loan.due_soon:1:2")
        send_to(member, dedupe_key="loan.due_soon:1:2")
        assert TelegramMessage.objects.count() == 1
        assert EmailMessage.objects.count() == 1

    def test_a_failure_while_mirroring_never_takes_the_email_down(self, member, link):
        link(member, 111)
        with mock.patch("apps.telegram.notify.summary", side_effect=RuntimeError("boom")):
            created = send_to(member)
        assert len(created) == 1 and not TelegramMessage.objects.exists()

    def test_a_database_error_while_mirroring_leaves_the_callers_transaction_usable(
        self, member, link
    ):
        """A real database error (not a Python one) while reading who gets a copy would abort
        the caller's transaction, rolling back the change and its email, unless it is contained."""

        def broken(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 / 0")

        link(member, 111)
        with mock.patch("apps.telegram.notify.enabled_users", side_effect=broken):
            created = send_to(member)
        # This query fails with "current transaction is aborted" if the error escaped.
        assert EmailMessage.objects.filter(to_email=member.email).count() == 1
        assert len(created) == 1 and not TelegramMessage.objects.exists()

    def test_several_people_are_decided_together_each_by_their_own_rights_and_choice(
        self, make_user, link
    ):
        """The permission and the choice are read for everyone at once: each person still gets
        exactly their own answer (a mix-up between people would show here)."""
        allowed = [make_user(f"ops{i}@example.com", role="OSC Staff") for i in range(3)]
        opted_out = make_user("quiet@example.com", role="OSC Staff")
        opted_in = make_user("loud@example.com", role="OSC Staff")
        no_right = make_user("plain@example.com")  # a Committee Member: no OSC categories
        for n, user in enumerate([*allowed, opted_out, opted_in, no_right], start=1):
            link(user, 1000 + n)
        TelegramPreference.objects.create(user=opted_out, category="ops_requests", enabled=False)
        TelegramPreference.objects.create(user=opted_in, category="ops_requests", enabled=True)
        # Someone else's choice for another category, and for the same one, must not leak across.
        TelegramPreference.objects.create(user=allowed[0], category="loan_updates", enabled=False)
        everyone = [*allowed, opted_out, opted_in, no_right]

        queued = notify.mirror(
            "ops_requests",
            service.recipients_for(*everyone),
            content(),
            event="loan.requested",
        )

        got = set(TelegramMessage.objects.values_list("user__email", flat=True))
        assert queued == 4
        assert got == {u.email for u in [*allowed, opted_in]}


class TestTheQueryCountDoesNotGrowWithTheRecipients:
    """`mirror` runs inside the caller's request transaction. Deciding who gets a copy used to
    cost a role and a preference query per person: thirty staff added sixty to the request."""

    def mirror_reads(self, make_user, link, first_id, count):
        """Queue the alert for `count` linked staff, a third of whom switched it off on Telegram.
        Returns how many were queued, how many opted out, and the SELECTs `mirror` ran."""
        users = [
            make_user(f"staff{first_id + i}@example.com", role="OSC Staff") for i in range(count)
        ]
        for i, user in enumerate(users):
            link(user, first_id + i)
        opted_out = users[::3]
        TelegramPreference.objects.bulk_create(
            [TelegramPreference(user=u, category="ops_requests", enabled=False) for u in opted_out]
        )
        # Fresh instances, as a caller that had not loaded the roles would hand over.
        fresh = list(User.objects.filter(pk__in=[u.pk for u in users]).order_by("pk"))
        with CaptureQueriesContext(connection) as queries:
            queued = notify.mirror(
                "ops_requests",
                service.recipients_for(*fresh),
                content(),
                event="loan.requested",
                related=("loan", 7),
            )
        # Each queued copy costs a savepoint and an insert; the question is the reads.
        reads = [q["sql"] for q in queries if q["sql"].lstrip().upper().startswith("SELECT")]
        return queued, len(opted_out), reads

    def test_deciding_who_gets_a_copy_costs_the_same_for_three_people_or_twenty(
        self, make_user, link
    ):
        queued3, off3, reads3 = self.mirror_reads(make_user, link, 100, 3)
        queued20, off20, reads20 = self.mirror_reads(make_user, link, 200, 20)
        assert (queued3, queued20) == (3 - off3, 20 - off20)
        assert len(reads20) == len(reads3)
        # The accounts, the roles and the choices: one read each, not one per person.
        assert len(reads20) <= 3, reads20


class TestWhatItSays:
    def test_a_summary_leaves_out_what_people_typed(self):
        text = notify.summary(
            content(
                details=[
                    ("Reference", "LN-00001"),
                    ("Purpose", "Orientation camp, call me on 9123 4567"),
                    ("Remarks", "Do not tell Alice"),
                    ("Contact email", "borrower@example.com"),
                    ("Something new", "unlisted rows are dropped"),
                ]
            )
        )
        assert "LN-00001" in text
        for secret in ("9123", "Alice", "borrower@example.com", "unlisted", "Purpose", "Remarks"):
            assert secret not in text

    def test_the_digests_rows_are_kept(self):
        text = notify.summary(
            content(details=[("Overdue loans", "3"), ("Due back in the next 2 days", "4")])
        )
        assert "<b>Overdue loans:</b> 3" in text and "Due back in the next 2 days" in text

    def test_everything_is_escaped(self):
        text = notify.summary(
            content(
                subject="<script>x</script> & co", paragraphs=["a < b"], notes=["Reason:\n<i>"]
            ),
            "loan.due_soon",
        )
        assert "<script>" not in text and "&lt;script&gt;" in text and "a &lt; b" in text
        assert "<i>" not in text

    def test_a_long_note_is_cut(self):
        text = notify.summary(content(notes=["Reason:\n" + "word " * 200]))
        assert "<b>Reason:</b>" in text and text.count("word") < 60 and text.endswith("…")

    def test_a_new_request_sends_no_paragraph_because_it_names_the_contact(self):
        text = notify.summary(
            content(paragraphs=["Alice Tan (call 9123 4567) from OSC has requested equipment."]),
            "loan.requested",
        )
        assert "Alice" not in text and "9123" not in text

    def test_an_event_nobody_has_classified_sends_no_paragraph(self):
        assert "hello" not in notify.summary(content(paragraphs=["hello"]), "something.new")
        assert "hello" not in notify.summary(content(paragraphs=["hello"]))

    def test_the_remarks_inside_a_return_problem_row_are_left_out(self):
        text = notify.summary(
            content(
                details=[
                    ("Loan", "LN-00001"),
                    ("Items", "Projector x 1: Damaged (dropped by John, phone 8123 0000)"),
                ]
            ),
            "loan.return_problem",
        )
        assert "LN-00001" in text and "8123" not in text and "John" not in text

    def test_only_the_opening_paragraphs_are_kept(self):
        text = notify.summary(content(paragraphs=["one", "two", "three"]), "loan.due_soon")
        assert "two" in text and "three" not in text


class TestButtons:
    def test_a_new_request_offers_approve_and_reject_and_a_view_button(self):
        rows = notify.buttons(content(), "loan.requested", ("loan", 7))
        assert [b["callback_data"] for b in rows[0]] == ["a:l:7:approve", "a:l:7:reject"]
        assert rows[1][0]["url"].startswith("https://")
        storage = notify.buttons(content(), "storage.requested", ("storage", 3))
        assert storage[0][0]["callback_data"] == "a:s:3:approve"

    def test_other_events_only_get_the_view_button(self):
        rows = notify.buttons(content(), "loan.approved", ("loan", 7))
        assert len(rows) == 1 and "url" in rows[0][0]

    def test_a_kind_of_message_can_be_switched_off_from_it(self):
        rows = notify.buttons(content(), "loan.due_soon", ("loan", 7), "loan_reminders")
        assert rows[-1] == [
            {"text": "🔕 Turn off Loan reminders", "callback_data": "q:off:loan_reminders"}
        ]

    def test_without_a_kind_there_is_no_switch(self):
        rows = notify.buttons(content(), "loan.approved", ("loan", 7))
        assert all(not b.get("callback_data", "").startswith("q:") for row in rows for b in row)

    def test_no_link_button_when_the_site_is_not_https(self, settings):
        settings.PUBLIC_BASE_URL = "http://localhost:5173"
        assert notify.buttons(content(), "loan.approved", ("loan", 7)) == []


class TestPreferences:
    def test_everything_is_on_until_the_person_says_otherwise(self, member, staff):
        assert set(notify.preference_map(member).values()) == {True}
        assert "ops_requests" in notify.preference_map(staff)
        assert "ops_requests" not in notify.preference_map(member)

    def test_choices_are_saved_and_unknown_or_unavailable_ones_refused(self, member):
        assert notify.preference_map(member)["loan_updates"] is True
        notify.set_preferences(member, {"loan_updates": False})
        assert notify.preference_map(member)["loan_updates"] is False
        with pytest.raises(ValueError):
            notify.set_preferences(member, {"ops_requests": True})


class TestTheWorkerSendsThem:
    @responses.activate
    def test_a_worker_pass_delivers_telegram_as_well_as_email(self, member, link):
        link(member, 111)
        responses.add(
            responses.POST,
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"ok": True, "result": {}},
        )
        send_to(member)
        with mock.patch(
            "apps.notifications.management.commands.run_worker.run_due_jobs",
            return_value=JobsReport(),
        ):
            call_command("run_worker", "--once")
        assert TelegramMessage.objects.get().status == "sent"
        assert EmailMessage.objects.get().status == "sent"

    def test_a_broken_telegram_pass_fails_the_run_but_not_the_email(self, member, link):
        from django.core.management import CommandError

        link(member, 111)
        send_to(member)
        with (
            mock.patch(
                "apps.notifications.management.commands.run_worker.run_due_jobs",
                return_value=JobsReport(),
            ),
            mock.patch(
                "apps.notifications.management.commands.run_worker.deliver_telegram",
                side_effect=RuntimeError("boom"),
            ),
            pytest.raises(CommandError, match="Telegram delivery failed"),
        ):
            call_command("run_worker", "--once")
        assert EmailMessage.objects.get().status == "sent"
