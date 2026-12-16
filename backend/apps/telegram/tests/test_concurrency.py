"""Properties that are about concurrent requests, so they run with real connections (threads,
PostgreSQL, `django_db(transaction=True)`): a mock cannot show a lost race."""

import threading

import pytest
from django.db import connections
from django.test import Client

from apps.accounts.models import TokenScope
from apps.audit.models import AuditEntry
from apps.telegram import linking
from apps.telegram.models import LinkChallenge, SeenUpdate

from .conftest import Gateway, callbacks, texts

pytestmark = pytest.mark.django_db(transaction=True)


def together(count, work):
    """Run `work(i)` in `count` threads released at the same moment; return their results."""
    barrier = threading.Barrier(count)
    results, errors = [None] * count, []

    def run(i):
        try:
            barrier.wait(timeout=10)
            results[i] = work(i)
        except Exception as exc:  # reported by the test, not swallowed
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "a request is still stuck after 30 seconds"
    assert not errors, errors
    return results


def test_two_presses_of_one_confirmation_change_things_once(
    staff, member, link, make_item, make_loan
):
    link(staff, 222, "osc_staff", access=TokenScope.READ_WRITE)
    loan = make_loan(member, [(make_item("Stool", owned=10), 2)])
    bot = Gateway(Client())
    asked = bot.tap(f"a:l:{loan.pk}:approve", uid=222, username="osc_staff")
    (confirm,) = [c for c in callbacks(asked) if c.startswith("ok:")]

    answers = together(
        4,
        lambda i: Gateway(Client(), 5000 + i * 100).tap(confirm, uid=222, username="osc_staff"),
    )

    done = [a for a in answers if any(t.startswith("✅") for t in texts(a))]
    assert len(done) == 1, answers
    assert AuditEntry.objects.filter(action="loan.approved").count() == 1


def test_two_presses_of_a_confirmation_that_creates_something_create_it_once(
    member, link, make_item, today
):
    """`request_loan` makes a new loan every time it runs and nothing else would stop a second one,
    so this is the case that shows the claim is atomic (approving twice is stopped by the loan's
    own status, which would hide a broken claim)."""
    from datetime import timedelta

    from django.db import transaction
    from django.utils import timezone

    from apps.loans.models import Loan
    from apps.telegram import flows
    from apps.telegram.models import Pending, TelegramAccount
    from apps.telegram.render import Reply

    link(member, 111, "wendy_m", access=TokenScope.READ_WRITE)
    item = make_item("Stool", owned=10)
    pending = Pending.objects.create(
        telegram_id=111,
        kind="tool",
        payload={
            "tool": "request_loan",
            "args": {
                "committee_id": member.committees.get().pk,
                "contact_name": "Wendy",
                "needed_from": (today + timedelta(days=1)).isoformat(),
                "due_date": (today + timedelta(days=3)).isoformat(),
                "lines": [{"item_id": item.pk, "qty": 1}],
            },
        },
        expires_at=timezone.now() + timedelta(minutes=5),
    )

    def press(i):
        # What the gateway does, minus the HTTP: a transaction, the person's account, the press.
        with transaction.atomic():
            account = TelegramAccount.objects.select_related("user__role").get(telegram_id=111)
            flows.confirm_pressed(account, str(pending.pk), Reply(111, "cb", 5), confirmed=True)

    together(4, press)
    assert Loan.objects.count() == 1


def test_the_same_update_delivered_at_once_is_handled_once(member, link, settings):
    link(member, 111, "wendy_m")
    update = {
        "update_id": 31337,
        "message": {
            "message_id": 1,
            "text": "/help",
            "from": {"id": 111, "username": "wendy_m"},
            "chat": {"id": 111, "type": "private"},
        },
    }
    answers = together(4, lambda i: Gateway(Client()).post(update).json()["actions"])
    assert sum(1 for a in answers if a) == 1
    assert SeenUpdate.objects.filter(update_id=31337).count() == 1


def test_a_code_cannot_be_confirmed_into_two_accounts(member, make_user, link):
    """Two people racing to confirm the same Telegram account: one wins, the other is refused."""
    other = make_user("other@example.com")
    codes = []
    for user in (member, other):
        started = linking.start_site_link(user)
        bound = linking.bind_start_token(started.token, telegram_id=777, username="")
        assert bound.code or bound.problem
        codes.append(bound.code)
    # Only one of them can have bound the same Telegram id to a challenge and then to an account.
    verified = []
    for user, code in zip((member, other), codes, strict=True):
        if code:
            linking.verify_code(user, code)
            verified.append(user)

    outcomes = together(len(verified), lambda i: _confirm(verified[i]))
    assert sorted(outcomes).count("linked") == 1
    assert LinkChallenge.objects.filter(telegram_id=777).count() <= 2


def _confirm(user):
    from apps.core.exceptions import DomainError

    try:
        linking.confirm_link(user)
    except DomainError as exc:
        return exc.code
    return "linked"
