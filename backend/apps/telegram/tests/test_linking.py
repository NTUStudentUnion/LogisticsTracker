"""The rules of linking, through the service (the REST API and the bot are thin over it)."""

import hashlib
from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.models import TokenScope
from apps.audit.models import AuditEntry
from apps.core.exceptions import Conflict, DomainError
from apps.telegram import linking
from apps.telegram.models import LinkChallenge, TelegramAccount, TelegramMessage

from .conftest import callbacks, texts

pytestmark = pytest.mark.django_db


def site_challenge(user, telegram_id=111, username="wendy_m"):
    """A site-started link that the person has opened in Telegram: returns the code."""
    started = linking.start_site_link(user)
    bound = linking.bind_start_token(started.token, telegram_id=telegram_id, username=username)
    assert bound.code, bound
    return bound.code


class TestStartingOnTheSite:
    def test_makes_a_deep_link_and_keeps_only_a_digest_of_the_token(self, member):
        started = linking.start_site_link(member)
        assert started.deep_link == f"https://t.me/TestLogisticsBot?start={started.token}"
        assert len(started.token) <= 64
        row = LinkChallenge.objects.get(user=member)
        assert started.token not in (row.start_token_hash or "")
        assert row.start_token_hash != hashlib.sha256(started.token.encode()).hexdigest()
        assert row.origin == "site"

    def test_a_second_request_replaces_the_first(self, member):
        first = linking.start_site_link(member)
        linking.start_site_link(member)
        assert LinkChallenge.objects.filter(user=member).count() == 1
        assert (
            linking.bind_start_token(first.token, telegram_id=1, username="").problem == "invalid"
        )

    def test_refused_while_linked(self, member, link):
        link(member, 111)
        with pytest.raises(Conflict):
            linking.start_site_link(member)

    def test_refused_when_the_bot_is_off(self, member, settings):
        settings.TELEGRAM_ENABLED = False
        with pytest.raises(DomainError) as refused:
            linking.start_site_link(member)
        assert refused.value.code == "telegram_disabled"

    def test_asking_over_and_over_is_limited(self, member):
        for _ in range(linking.START_LIMIT):
            linking.start_site_link(member)
        with pytest.raises(DomainError) as refused:
            linking.start_site_link(member)
        assert refused.value.status_code == 429


class TestBindingTheStartToken:
    def test_a_live_token_returns_a_code_and_fixes_the_account(self, member):
        started = linking.start_site_link(member)
        bound = linking.bind_start_token(started.token, telegram_id=111, username="@Wendy_M")
        assert len(bound.code) == 8 and bound.code.isdigit()
        assert bound.person == member.display_name
        row = LinkChallenge.objects.get(user=member)
        assert (row.telegram_id, row.telegram_username) == (111, "Wendy_M")
        assert bound.code not in row.code_hash

    def test_an_unknown_or_expired_token_is_just_invalid(self, member):
        assert linking.bind_start_token("nope", telegram_id=1, username="").problem == "invalid"
        started = linking.start_site_link(member)
        with freeze_time(timezone.now() + linking.CODE_LIFETIME + timedelta(seconds=1)):
            assert (
                linking.bind_start_token(started.token, telegram_id=1, username="").problem
                == "invalid"
            )

    def test_a_forwarded_link_cannot_be_taken_by_a_second_account(self, member):
        started = linking.start_site_link(member)
        linking.bind_start_token(started.token, telegram_id=111, username="wendy_m")
        stranger = linking.bind_start_token(started.token, telegram_id=222, username="mallory")
        assert stranger.problem == "invalid" and stranger.code is None
        assert LinkChallenge.objects.get(user=member).telegram_id == 111

    def test_pressing_start_again_replaces_the_code(self, member):
        started = linking.start_site_link(member)
        first = linking.bind_start_token(started.token, telegram_id=111, username="w_w_w").code
        second = linking.bind_start_token(started.token, telegram_id=111, username="w_w_w").code
        with pytest.raises(DomainError):
            linking.verify_code(member, first)
        assert linking.verify_code(member, second)

    def test_an_account_that_is_already_linked_is_told_so(self, member, make_user, link):
        link(make_user("other@example.com"), 111)
        started = linking.start_site_link(member)
        assert (
            linking.bind_start_token(started.token, telegram_id=111, username="").problem
            == "linked"
        )


class TestTypingTheCode:
    def test_right_code_shows_which_account_but_links_nothing(self, member):
        code = site_challenge(member, username="wendy_m")
        preview = linking.verify_code(member, f"{code[:4]} {code[4:]}")
        assert (preview.username, preview.origin) == ("wendy_m", "site")
        assert not TelegramAccount.objects.exists()

    def test_five_wrong_codes_end_the_challenge(self, member):
        code = site_challenge(member)
        wrong = "0" * 8 if code != "0" * 8 else "1" * 8
        for _ in range(linking.MAX_WRONG_CODES - 1):
            with pytest.raises(DomainError) as refused:
                linking.verify_code(member, wrong)
            assert refused.value.code == "invalid_code"
        with pytest.raises(DomainError) as ended:
            linking.verify_code(member, wrong)
        assert ended.value.code == "challenge_ended"
        with pytest.raises(DomainError):  # even the right code is useless now
            linking.verify_code(member, code)

    def test_a_code_that_is_not_eight_digits_is_refused_without_a_lookup(self, member):
        site_challenge(member)
        for typed in ["", "1234", "abcdefgh", "123456789", "1234567"]:
            with pytest.raises(DomainError):
                linking.verify_code(member, typed)

    def test_another_person_cannot_use_someone_elses_site_code(self, member, make_user):
        code = site_challenge(member)
        with pytest.raises(DomainError):
            linking.verify_code(make_user("other@example.com"), code)

    def test_an_expired_code_is_refused(self, member):
        code = site_challenge(member)
        later = timezone.now() + linking.CODE_LIFETIME + timedelta(seconds=1)
        with freeze_time(later), pytest.raises(DomainError):
            linking.verify_code(member, code)

    def test_guessing_is_limited_across_challenges(self, member, settings):
        wrong = "00000000"
        refusals = []
        for _ in range(linking.CODE_TRIES + 2):
            with pytest.raises(DomainError) as refused:
                linking.verify_code(member, wrong)
            refusals.append(refused.value.code)
        assert refusals[: linking.CODE_TRIES] == ["invalid_code"] * linking.CODE_TRIES
        assert refusals[-1] == "rate_limited"


class TestACodeStartedInTelegram:
    def test_the_person_claims_it_on_the_site(self, member):
        bound = linking.start_bot_link(telegram_id=555, username="wendy_m")
        preview = linking.verify_code(member, bound.code)
        assert (preview.username, preview.origin) == ("wendy_m", "bot")
        linked = linking.confirm_link(member)
        assert linked.account.telegram_id == 555 and linked.account.method == "otp_bot"

    def test_a_code_claimed_by_one_person_is_no_use_to_another(self, member, make_user):
        bound = linking.start_bot_link(telegram_id=555, username="")
        linking.verify_code(member, bound.code)
        with pytest.raises(DomainError):
            linking.verify_code(make_user("other@example.com"), bound.code)

    def test_one_live_code_per_telegram_account(self, member):
        first = linking.start_bot_link(telegram_id=555, username="").code
        second = linking.start_bot_link(telegram_id=555, username="").code
        assert LinkChallenge.objects.filter(telegram_id=555).count() == 1
        with pytest.raises(DomainError):
            linking.verify_code(member, first)
        assert linking.verify_code(member, second)

    def test_already_linked_accounts_are_told_so(self, make_user, link):
        link(make_user("other@example.com"), 555)
        assert linking.start_bot_link(telegram_id=555, username="").problem == "linked"

    def test_asking_for_codes_over_and_over_is_limited(self):
        for _ in range(linking.START_LIMIT):
            linking.start_bot_link(telegram_id=555, username="")
        with pytest.raises(DomainError) as refused:
            linking.start_bot_link(telegram_id=555, username="")
        assert refused.value.status_code == 429


class TestConfirming:
    def test_needs_a_verified_code(self, member):
        site_challenge(member)
        with pytest.raises(DomainError) as refused:
            linking.confirm_link(member)
        assert refused.value.code == "no_challenge"

    def test_links_read_only_audits_and_says_so_in_telegram(self, member):
        code = site_challenge(member, telegram_id=111, username="wendy_m")
        linking.verify_code(member, code)
        linked = linking.confirm_link(member)
        account = linked.account
        assert (account.user, account.telegram_id, account.username) == (member, 111, "wendy_m")
        assert account.access == TokenScope.READ
        entry = AuditEntry.objects.get(action="telegram.linked")
        assert entry.actor == member and "wendy_m" in entry.summary
        note = TelegramMessage.objects.get(event="telegram.linked")
        assert note.chat_id == 111 and "/unlink" in note.text and member.display_name in note.text
        assert [b["callback_data"] for row in note.buttons for b in row] == ["m:home", "m:access"]
        assert not LinkChallenge.objects.exists()

    def test_a_confirmed_challenge_cannot_be_used_again(self, member):
        code = site_challenge(member)
        linking.verify_code(member, code)
        linking.confirm_link(member)
        with pytest.raises(DomainError) as refused:
            linking.confirm_link(member)
        assert refused.value.code == "no_challenge"

    def test_one_telegram_account_cannot_serve_two_people(self, member, make_user, link):
        code = site_challenge(member, telegram_id=111)
        linking.verify_code(member, code)
        link(make_user("other@example.com"), 111)  # someone else got there first
        with pytest.raises(Conflict) as refused:
            linking.confirm_link(member)
        assert refused.value.code == "telegram_taken"
        assert not TelegramAccount.objects.filter(user=member).exists()

    def test_an_inactive_person_cannot_link(self, member):
        code = site_challenge(member)
        linking.verify_code(member, code)
        member.is_active = False
        member.save()
        with pytest.raises(DomainError):
            linking.confirm_link(member)


class TestTheTypedHandle:
    def link_as(self, user, username, handle=""):
        user.telegram = handle
        user.save()
        code = site_challenge(user, telegram_id=111, username=username)
        linking.verify_code(user, code)
        return linking.confirm_link(user)

    def test_a_blank_handle_is_filled_in_and_is_then_verified(self, member):
        linked = self.link_as(member, "wendy_m")
        member.refresh_from_db()
        assert linked.handle == "filled" and member.telegram == "@wendy_m"
        assert linking.handle_state(member, linked.account) == "verified"
        assert AuditEntry.objects.filter(action="profile.updated").exists()

    def test_a_matching_handle_in_other_capitals_takes_telegrams(self, member):
        linked = self.link_as(member, "Wendy_M", handle="@wendy_m")
        member.refresh_from_db()
        assert linked.handle == "matches" and member.telegram == "@Wendy_M"

    def test_a_different_handle_is_left_alone_and_reported(self, member):
        linked = self.link_as(member, "someone_else", handle="@wendy_m")
        member.refresh_from_db()
        assert linked.handle == "mismatch" and member.telegram == "@wendy_m"
        assert linking.handle_state(member, linked.account) == "mismatch"

    def test_the_person_may_take_telegrams_or_keep_theirs(self, member):
        self.link_as(member, "someone_else", handle="@wendy_m")
        assert linking.choose_handle(member, "keep") == "mismatch"
        member.refresh_from_db()
        assert member.telegram == "@wendy_m"
        assert linking.choose_handle(member, "telegram") == "verified"
        member.refresh_from_db()
        assert member.telegram == "@someone_else"

    def test_an_account_without_a_username_links_and_leaves_the_handle(self, member):
        linked = self.link_as(member, "", handle="@wendy_m")
        assert linked.handle == "none"
        assert linking.handle_state(member, linked.account) == "unverified"
        with pytest.raises(DomainError):
            linking.choose_handle(member, "telegram")

    def test_editing_the_handle_makes_it_unverified_again(self, member):
        linked = self.link_as(member, "wendy_m")
        member.telegram = "@somebody_else"
        member.save()
        assert linking.handle_state(member, linked.account) == "mismatch"

    def test_nothing_to_choose_without_a_link(self, member):
        with pytest.raises(DomainError):
            linking.choose_handle(member, "keep")

    def test_a_username_telegram_sends_that_could_not_be_a_handle_is_dropped(self):
        assert linking.clean_username("ab") == ""
        assert linking.clean_username("@fine_name") == "fine_name"
        assert linking.clean_username("bad name") == ""
        assert linking.clean_username(None) == ""


class TestFollowingRenames:
    def test_a_verified_handle_follows_a_new_username(self, member):
        linked = TestTheTypedHandle().link_as(member, "wendy_m")
        linking.sync_username(linked.account, "wendy_new")
        member.refresh_from_db()
        linked.account.refresh_from_db()
        assert linked.account.username == "wendy_new" and member.telegram == "@wendy_new"

    def test_an_unverified_handle_is_left_alone(self, member):
        linked = TestTheTypedHandle().link_as(member, "someone_else", handle="@wendy_m")
        linking.sync_username(linked.account, "someone_new")
        member.refresh_from_db()
        assert member.telegram == "@wendy_m"

    def test_losing_the_username_keeps_the_handle_but_it_is_no_longer_verified(self, member):
        linked = TestTheTypedHandle().link_as(member, "wendy_m")
        linking.sync_username(linked.account, "")
        member.refresh_from_db()
        linked.account.refresh_from_db()
        assert member.telegram == "@wendy_m"
        assert linking.handle_state(member, linked.account) == "unverified"


class TestAccessAndUnlinking:
    def test_access_changes_are_audited_and_told_to_telegram(self, member, link):
        link(member, 111)
        account = linking.set_access(member, TokenScope.READ_WRITE)
        assert account.allows_write
        assert AuditEntry.objects.filter(action="telegram.access_changed").count() == 1
        assert "change things" in TelegramMessage.objects.get(event="telegram.access_changed").text
        linking.set_access(member, TokenScope.READ_WRITE)  # no change, nothing more to say
        assert TelegramMessage.objects.filter(event="telegram.access_changed").count() == 1

    def test_only_read_or_read_write(self, member, link):
        link(member, 111)
        with pytest.raises(DomainError):
            linking.set_access(member, "admin")

    def test_unlinking_cancels_what_was_waiting_but_says_goodbye(self, member, link):
        account = link(member, 111)
        waiting = TelegramMessage.objects.create(chat_id=111, event="loan.due_soon", text="x")
        linking.unlink(account, member)
        waiting.refresh_from_db()
        assert waiting.status == "cancelled"
        assert not TelegramAccount.objects.exists()
        bye = TelegramMessage.objects.get(event="telegram.unlinked")
        assert bye.status == "pending" and bye.chat_id == 111
        assert AuditEntry.objects.filter(action="telegram.unlinked").exists()

    def test_unlinking_with_the_bot_queues_no_note_because_the_chat_already_shows_it(
        self, member, link
    ):
        account = link(member, 111)
        waiting = TelegramMessage.objects.create(chat_id=111, event="loan.due_soon", text="x")
        linking.unlink(account, member, via_bot=True)
        waiting.refresh_from_db()
        assert waiting.status == "cancelled"
        assert not TelegramAccount.objects.exists()
        assert not TelegramMessage.objects.filter(event="telegram.unlinked").exists()
        entry = AuditEntry.objects.get(action="telegram.unlinked")
        assert entry.actor == member and "in Telegram" in entry.summary

    def test_send_unlink_then_confirm_gives_one_message_and_no_outbox_note(
        self, gateway, member, link
    ):
        link(member, 111, "wendy_m")
        asked = gateway.say("/unlink")
        (confirm,) = [c for c in callbacks(asked) if c.startswith("ok:")]
        done = gateway.tap(confirm)
        assert texts(done) == ["Disconnected. You can link again from your Profile page."]
        assert not TelegramAccount.objects.exists()
        assert not TelegramMessage.objects.filter(event="telegram.unlinked").exists()

    def test_unlinking_from_the_site_still_queues_the_note(self, api_client, member, link):
        link(member, 111)
        assert api_client(member).delete("/api/v1/me/telegram/").status_code == 204
        note = TelegramMessage.objects.get(event="telegram.unlinked")
        assert note.chat_id == 111 and "no longer linked" in note.text
        assert "administrator" not in note.text

    def test_an_administrator_unlinking_through_the_users_api_still_queues_the_note(
        self, api_client, member, link, make_user
    ):
        link(member, 111)
        admin = make_user("admin@example.com", role="Admin")
        response = api_client(admin).post(f"/api/v1/users/{member.pk}/unlink-telegram/")
        assert response.status_code == 204
        assert "administrator" in TelegramMessage.objects.get(event="telegram.unlinked").text

    def test_an_administrator_ending_a_link_says_so(self, member, link, make_user):
        admin = make_user("admin@example.com", role="Admin")
        account = link(member, 111)
        linking.unlink(account, admin)
        assert "administrator" in TelegramMessage.objects.get(event="telegram.unlinked").text
        entry = AuditEntry.objects.get(action="telegram.unlinked")
        assert entry.actor == admin and member.email in entry.summary
