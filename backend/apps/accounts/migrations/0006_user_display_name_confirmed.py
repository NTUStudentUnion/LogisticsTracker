"""Record whether a person has chosen their display name, so an invitation can be sent by email alone.

Every account that exists has a name somebody chose, so the column starts true (`db_default`, so that the
previous release's inserts, which do not know the column, still work). The one exception is an invitation
that has not been used yet and whose name is only its address's local part: that is what the old code wrote
when the name was left blank, so it is marked as a guess and its person is asked at their first sign-in.
"""

from django.db import migrations, models


def mark_guessed_names(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    pending = User.objects.filter(microsoft_oid__isnull=True, display_name_confirmed=True)
    for user in pending.only("id", "email", "display_name").iterator():
        if user.display_name == user.email.split("@")[0]:
            User.objects.filter(pk=user.pk).update(display_name_confirmed=False)


class Migration(migrations.Migration):
    # deploy-safe: fills only the column this migration adds, which the old code never reads; idempotent

    dependencies = [
        ("accounts", "0005_oauth_refresh_grace"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="display_name_confirmed",
            field=models.BooleanField(
                db_default=True,
                default=True,
                help_text=(
                    "False while the display name is only a guess (from the email, then from"
                    " Microsoft at sign-in); the person is asked to choose their name, which sets it."
                ),
            ),
        ),
        migrations.RunPython(mark_guessed_names, migrations.RunPython.noop),
    ]
