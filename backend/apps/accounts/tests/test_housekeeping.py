"""Housekeeping of OAuth leftovers: what goes, and what is kept for the audit trail."""

from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts import jobs, oauth, services
from apps.accounts.models import AccessToken, OAuthClient, OAuthCode, OAuthConnection
from apps.audit.models import AuditEntry
from apps.notifications.jobs import REGISTRY

pytestmark = pytest.mark.django_db

NOW = "2026-12-15 12:00:00"


@pytest.fixture
def client():
    return OAuthClient.objects.create(
        client_id="c1", name="Claude", redirect_uris=["https://claude.ai/cb"]
    )


@pytest.fixture
def connection(member, client):
    return OAuthConnection.objects.create(
        user=member,
        client=client,
        scope="read",
        prefix="abcd1234",
        refresh_hash="r" * 64,
        expires_at=timezone.now() + timedelta(days=90),
    )


def make_code(member, client, n, *, expired_days_ago):
    return OAuthCode.objects.create(
        code_hash=f"{n:064d}",
        client=client,
        user=member,
        scope="read",
        redirect_uri="https://claude.ai/cb",
        code_challenge="x" * 43,
        expires_at=timezone.now() - timedelta(days=expired_days_ago),
    )


def make_oauth_token(member, connection, n, *, expired_days_ago):
    return AccessToken.objects.create(
        user=member,
        name="Claude",
        token_hash=f"{n:064x}",
        prefix=connection.prefix,
        scope="read",
        expires_at=timezone.now() - timedelta(days=expired_days_ago),
        connection=connection,
    )


def run():
    jobs.delete_oauth_leftovers(timezone.now())


@freeze_time(NOW)
class TestOAuthHousekeeping:
    def test_it_is_registered_to_run_daily(self):
        assert REGISTRY["housekeeping-oauth"].every == timedelta(days=1)

    def test_codes_that_ran_out_over_a_day_ago_go_and_recent_ones_stay(self, member, client):
        old = make_code(member, client, 1, expired_days_ago=2)
        just_expired = make_code(member, client, 2, expired_days_ago=0)
        live = make_code(member, client, 3, expired_days_ago=-1)  # expires tomorrow
        run()
        assert set(OAuthCode.objects.values_list("pk", flat=True)) == {just_expired.pk, live.pk}
        assert old.pk not in set(OAuthCode.objects.values_list("pk", flat=True))

    def test_oauth_access_tokens_long_expired_go_and_recent_ones_stay(self, member, connection):
        old = make_oauth_token(member, connection, 1, expired_days_ago=8)
        recent = make_oauth_token(member, connection, 2, expired_days_ago=3)
        live = make_oauth_token(member, connection, 3, expired_days_ago=-1)
        run()
        assert set(AccessToken.objects.values_list("pk", flat=True)) == {recent.pk, live.pk}
        assert old.pk not in set(AccessToken.objects.values_list("pk", flat=True))

    def test_personal_access_keys_are_never_deleted_expired_or_revoked(self, member):
        expired = services.create_token(member, name="Old key").token
        revoked = services.create_token(member, name="Revoked key").token
        services.revoke_token(revoked, member)
        AccessToken.objects.filter(pk=expired.pk).update(
            expires_at=timezone.now() - timedelta(days=400)
        )
        AccessToken.objects.filter(pk=revoked.pk).update(
            expires_at=timezone.now() - timedelta(days=400)
        )
        run()
        assert set(AccessToken.objects.values_list("pk", flat=True)) == {expired.pk, revoked.pk}

    def test_connections_and_the_audit_trail_survive_even_when_ended_long_ago(
        self, member, connection
    ):
        oauth.disconnect(connection, member)
        OAuthConnection.objects.filter(pk=connection.pk).update(
            revoked_at=timezone.now() - timedelta(days=500),
            expires_at=timezone.now() - timedelta(days=400),
        )
        make_oauth_token(member, connection, 9, expired_days_ago=300)
        audit_before = AuditEntry.objects.count()
        run()
        assert OAuthConnection.objects.filter(pk=connection.pk).exists()
        assert AuditEntry.objects.count() == audit_before > 0
        assert not AccessToken.objects.filter(connection=connection).exists()

    def test_the_client_that_registered_is_left_alone(self, member, client):
        make_code(member, client, 1, expired_days_ago=30)
        run()
        assert OAuthClient.objects.filter(pk=client.pk).exists()

    def test_running_it_again_changes_nothing(self, member, client, connection):
        make_code(member, client, 1, expired_days_ago=5)
        keep = make_oauth_token(member, connection, 1, expired_days_ago=-1)
        run()
        run()
        assert OAuthCode.objects.count() == 0
        assert list(AccessToken.objects.values_list("pk", flat=True)) == [keep.pk]
