"""Add a Telegram handle to each person, and record whether they have been through the welcome step.

Both columns have a database default (`db_default`), so the previous release's inserts, which do not know
them, still work: a blank handle, and a profile that counts as completed. The second is right for everyone
who has signed in before, and for them the welcome step would only be a nuisance. The one exception is an
invitation that has not been used yet: its person has never signed in, so they are asked at their first
sign-in, as every new person is, and the data step below marks those.
"""

import apps.accounts.contacts
from django.db import migrations, models


def ask_pending_invitations(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User.objects.filter(microsoft_oid__isnull=True, profile_completed=True).update(
        profile_completed=False
    )


class Migration(migrations.Migration):
    # deploy-safe: fills only the column this migration adds, which the old code never reads; idempotent

    dependencies = [
        ("accounts", "0006_user_display_name_confirmed"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="profile_completed",
            field=models.BooleanField(
                db_default=True,
                default=False,
                help_text=(
                    "False until the person has been through the welcome step that asks for their"
                    " name, phone and Telegram at their first sign-in; the app shows it before"
                    " anything else."
                ),
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="telegram",
            field=models.CharField(
                blank=True,
                db_default="",
                help_text=(
                    "Telegram username, written with the @ in front (@example). Blank if not given."
                ),
                max_length=33,
                validators=[apps.accounts.contacts.validate_telegram_handle],
            ),
        ),
        migrations.RunPython(ask_pending_invitations, migrations.RunPython.noop),
    ]
