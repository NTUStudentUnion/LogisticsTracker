"""Load the reference data a fresh install needs. Safe to run on every deploy.

python manage.py seed_defaults

Creates the default roles, the committees, locations and conditions from the spreadsheet's Lists
tab, and invites INITIAL_ADMIN_EMAIL as the first administrator (only while no admin exists).
Anything already present is left alone, so edits made in the UI are never overwritten.
"""

from django.core.management.base import BaseCommand

from apps.accounts.seed import seed_initial_admin, seed_roles
from apps.catalog.seed import seed_catalog


class Command(BaseCommand):
    help = "Create default roles, lists and the first administrator (idempotent)."

    def handle(self, *args, **options):
        seed_roles()
        seed_catalog()
        admin = seed_initial_admin()
        if admin:
            self.stdout.write(f"Initial administrator: {admin.email}")
        self.stdout.write(self.style.SUCCESS("Defaults are in place."))
