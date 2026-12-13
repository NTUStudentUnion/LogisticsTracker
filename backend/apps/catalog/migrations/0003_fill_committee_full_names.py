"""Give the committees that already exist their full names and divisions, once.

`seed_defaults` runs on every deploy and only ever creates what is missing, so it cannot do this: a
committee that exists is never touched, which is what stops a deploy undoing an administrator's edit. This
runs once, fills only what is still blank, and never changes a name that has been set.

The table is a frozen copy of `apps.catalog.seed.COMMITTEES` as it stood for this release (a migration must
not change when the seed does). The names and divisions are the union's own, from ntususg.org.
"""

from django.db import migrations

# short name (compared ignoring capitals) -> (full name, division)
FULL_NAMES = {
    "CC": ("Communications Committee", "communications"),
    "CLO": ("Corporate Liaison Office", "finance"),
    "EC": ("Editorial Committee", "communications"),
    "FSO": ("Finance Strategy Office", "finance"),
    "HRC": ("Human Resource Committee", "secretariat"),
    "ITC": ("Information and Technology Committee", "secretariat"),
    "MODE": ("Ministerial Open Discussion and Events Committee", "student_activities"),
    "NTUFEST": ("NTU Fest Committee", "student_activities"),
    "OHC": ("Open House Committee", "student_activities"),
    "OLC": ("Orientation Liaison Committee", "student_activities"),
    "OSC": ("Operations Support Committee", "secretariat"),
    "PRC": ("Public Relations Committee", "communications"),
    "RPC": ("Research and Policy Committee", "policy"),
    "SIC": ("Student Integration Committee", "student_activities"),
    "STUDENTS UNION": ("NTU Students' Union", ""),
    "UOC": ("Union Orientation Committee", "student_activities"),
    "U-SHOP": ("U-Shop Committee", "finance"),
    "USO": ("Union Strategy Office", "secretariat"),
    "WIC": ("Wellbeing Initiatives Committee", "policy"),
    "WW": ("Welcome Week Committee", "student_activities"),
}


def fill_blanks(apps, schema_editor):
    Committee = apps.get_model("catalog", "Committee")
    for name, (full_name, division) in FULL_NAMES.items():
        rows = Committee.objects.filter(name__iexact=name)
        rows.filter(full_name="").update(full_name=full_name)
        if division:
            rows.filter(division="").update(division=division)


class Migration(migrations.Migration):
    # deploy-safe: writes only the two columns 0002 adds, which the old code never reads; idempotent

    dependencies = [
        ("catalog", "0002_committee_full_name_and_division"),
    ]

    operations = [
        migrations.RunPython(fill_blanks, migrations.RunPython.noop),
    ]
