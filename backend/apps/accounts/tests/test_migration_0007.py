"""Migration 0007 (Telegram and the welcome step), run on real rows.

People who exist when it is applied have already signed in, so the welcome step is not for them; the
exception is an invitation nobody has used yet, whose person has never seen the app.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("accounts", "0006_user_display_name_confirmed")]
AFTER = [("accounts", "0007_user_telegram_profile_completed")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_existing_people_skip_the_welcome_step_and_pending_invitations_do_not():
    try:
        old = _migrate(BEFORE)
        role = old.get_model("accounts", "Role").objects.create(name="Tester")
        User = old.get_model("accounts", "User")
        User.objects.create(email="in@example.com", display_name="In", role=role, microsoft_oid="a")
        User.objects.create(email="invited@example.com", display_name="Invited", role=role)

        new = _migrate(AFTER)
        User = new.get_model("accounts", "User")
        signed_in = User.objects.get(email="in@example.com")
        invited = User.objects.get(email="invited@example.com")
        assert (signed_in.profile_completed, signed_in.telegram) == (True, "")
        assert (invited.profile_completed, invited.telegram) == (False, "")
    finally:
        # Leave the schema where every other test expects it.
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        _migrate(latest)
