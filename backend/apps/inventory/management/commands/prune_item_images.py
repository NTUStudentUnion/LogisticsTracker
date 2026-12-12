"""Delete stored photo files that no photo row refers to.

    python manage.py prune_item_images --dry-run     # list what would go
    python manage.py prune_item_images               # delete files older than a day
    python manage.py prune_item_images --min-age-hours 0

Photo files are removed with their rows and when a failed upload is undone (see
`apps.inventory.services`), so there should be nothing to do. This is the safety net for what no
code path can catch: a worker killed between writing the files and committing, or a storage outage
during a delete. It only ever touches `items/<id>/<uuid>-(full|thumb).webp`, and by default leaves
files younger than a day alone, so an upload that is still in flight is never mistaken for a stray.
"""

import re
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.inventory import media
from apps.inventory.models import ItemImage

OURS = re.compile(
    r"^items/\d+/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-(full|thumb)\.webp$"
)


def _listdir(storage, name: str) -> tuple[list[str], list[str]]:
    try:
        return storage.listdir(name)
    except FileNotFoundError:
        return [], []


class Command(BaseCommand):
    help = "Delete stored photo files that no photo row refers to."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List the files, delete none.")
        parser.add_argument(
            "--min-age-hours",
            type=float,
            default=24.0,
            help="Leave files modified more recently than this alone (default 24).",
        )

    def handle(self, *args, dry_run: bool = False, min_age_hours: float = 24.0, **options):
        storage = media.storage()
        known = {
            key
            for image in ItemImage.objects.only("id", "item_id", "token").iterator()
            for key in (image.full_key, image.thumb_key)
        }
        cutoff = timezone.now() - timedelta(hours=min_age_hours)
        stray: list[str] = []
        for item_dir in _listdir(storage, "items")[0]:
            for name in _listdir(storage, f"items/{item_dir}")[1]:
                key = f"items/{item_dir}/{name}"
                if (
                    OURS.match(key)
                    and key not in known
                    and storage.get_modified_time(key) <= cutoff
                ):
                    stray.append(key)
        verb = "Would delete" if dry_run else "Deleting"
        for key in stray:
            self.stdout.write(f"{verb} {key}")
        if not dry_run:
            media.delete(stray)
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(stray)} stray photo file(s) {'found' if dry_run else 'removed'}."
            )
        )
