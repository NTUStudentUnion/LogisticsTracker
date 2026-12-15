"""The bot acts through the MCP tools, so it can never do more than the person's role and chosen
access allow, and it says so in the audit log."""

import pytest

from apps.accounts.models import AccessToken, Role, TokenScope
from apps.accounts.permissions import READ_ONLY_CODES
from apps.audit.models import AuditEntry
from apps.mcp import registry
from apps.telegram import principal

pytestmark = pytest.mark.django_db


class TestWhatAPrincipalMayDo:
    def test_read_only_holds_only_the_read_only_permissions(self, staff, link):
        account = link(staff, 1, access=TokenScope.READ)
        held = principal.TelegramPrincipal(account).effective_permissions
        assert held and held <= READ_ONLY_CODES
        assert not principal.can(account, "loans.manage")

    def test_read_and_act_is_the_whole_current_role(self, staff, link):
        account = link(staff, 1, access=TokenScope.READ_WRITE)
        assert principal.TelegramPrincipal(account).effective_permissions == staff.permission_codes
        assert principal.can(account, "loans.manage")

    def test_the_tools_offered_are_the_ones_an_access_key_would_be_offered(self, staff, link):
        """The same refusal rule serves a key and the bot: nothing is decided twice."""
        key = AccessToken(user=staff, name="k", scope=TokenScope.READ_WRITE)
        account = link(staff, 1, access=TokenScope.READ_WRITE)
        mine = {s.name for s in registry.visible_to(principal.TelegramPrincipal(account))}
        theirs = {s.name for s in registry.visible_to(key)}
        assert mine == theirs and "approve_loan" in mine

    def test_a_role_that_loses_a_permission_loses_it_on_the_next_call(self, staff, link):
        account = link(staff, 1, access=TokenScope.READ_WRITE)
        assert principal.call(account, "list_loans").ok
        staff.role = Role.objects.create(name="Nothing", permissions=[])
        staff.save()
        account = type(account).objects.select_related("user__role").get(pk=account.pk)
        outcome = principal.call(account, "list_loans")
        assert not outcome.ok and outcome.forbidden

    def test_a_deactivated_person_holds_nothing(self, staff, link):
        account = link(staff, 1, access=TokenScope.READ_WRITE)
        staff.is_active = False
        staff.save()
        account.refresh_from_db()
        assert principal.TelegramPrincipal(account).effective_permissions == frozenset()


class TestWhatItReports:
    def test_a_write_by_a_read_only_account_is_refused_and_leaves_nothing(
        self, staff, member, link, make_item, make_loan
    ):
        account = link(staff, 1, access=TokenScope.READ)
        loan = make_loan(member, [(make_item("Stool", owned=5), 1)])
        before = AuditEntry.objects.count()
        outcome = principal.call(account, "approve_loan", id=loan.pk)
        loan.refresh_from_db()
        assert not outcome.ok and outcome.forbidden and "read only" in outcome.message
        assert loan.status == "requested" and AuditEntry.objects.count() == before

    def test_a_write_names_telegram_in_the_audit_log(
        self, staff, member, link, make_item, make_loan
    ):
        account = link(staff, 4242, access=TokenScope.READ_WRITE)
        loan = make_loan(member, [(make_item("Stool", owned=5), 1)])
        assert principal.call(account, "approve_loan", id=loan.pk).ok
        entry = AuditEntry.objects.filter(action="loan.approved").latest("id")
        assert entry.via == "Telegram (4242)" and entry.actor == staff

    def test_an_access_key_is_labelled_as_before(self, staff):
        from apps.accounts import services

        token = services.create_token(staff, name="Laptop", scope="read_write").token
        assert registry.ToolContext(token).via == f"MCP: Laptop ({token.prefix})"

    def test_bad_arguments_and_unknown_tools_are_outcomes_not_crashes(self, staff, link):
        account = link(staff, 1, access=TokenScope.READ_WRITE)
        bad = principal.call(account, "get_loan", id="not-a-number")
        assert not bad.ok and bad.code == "invalid_arguments"
        assert not principal.call(account, "no_such_tool").ok

    def test_a_tool_never_reaches_the_edges_the_assistants_cannot(self, staff, link):
        """No tool edits people, roles or settings, so neither can the bot."""
        account = link(staff, 1, access=TokenScope.READ_WRITE)
        names = {s.name for s in registry.visible_to(principal.TelegramPrincipal(account))}
        assert not [
            n for n in names if any(w in n for w in ("user", "role", "setting", "token", "key"))
        ]
