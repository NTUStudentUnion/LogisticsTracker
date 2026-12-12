"""`prune_item_images`: removes only old, unreferenced files of our own naming."""

import os
import time
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

KEY = "items/{item}/{token}-{size}.webp"
TOKEN = "11111111-2222-4333-8444-555555555555"


def run(*args) -> str:
    out = StringIO()
    call_command("prune_item_images", *args, stdout=out)
    return out.getvalue()


def plant(settings, name: str, *, age_hours: float = 48) -> Path:
    path = Path(settings.MEDIA_ROOT, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFFxxxxWEBP")
    when = time.time() - age_hours * 3600
    os.utime(path, (when, when))
    return path


@pytest.mark.django_db
def test_files_without_a_row_are_removed_and_files_with_one_are_kept(
    item, add_photos, settings, stored_files
):
    (photo,) = add_photos(item)
    stray_full = plant(settings, KEY.format(item=item.id, token=TOKEN, size="full"))
    stray_thumb = plant(settings, KEY.format(item=item.id, token=TOKEN, size="thumb"))
    run("--min-age-hours", "0")
    assert not stray_full.exists() and not stray_thumb.exists()
    assert sorted(stored_files()) == sorted([photo.full_key, photo.thumb_key])


@pytest.mark.django_db
def test_dry_run_deletes_nothing_but_reports(item, settings):
    stray = plant(settings, KEY.format(item=item.id, token=TOKEN, size="full"))
    output = run("--dry-run")
    assert stray.exists()
    assert "Would delete" in output and TOKEN in output
    assert "1 stray photo file(s) found" in output


@pytest.mark.django_db
def test_recent_files_are_left_alone_by_default(item, settings):
    fresh = plant(settings, KEY.format(item=item.id, token=TOKEN, size="full"), age_hours=0.5)
    old = plant(settings, KEY.format(item=item.id, token=TOKEN, size="thumb"), age_hours=30)
    run()
    assert fresh.exists()  # could be an upload still in flight
    assert not old.exists()


@pytest.mark.django_db
def test_only_files_named_like_ours_are_ever_touched(item, settings):
    others = [
        plant(settings, f"items/{item.id}/notes.txt"),
        plant(settings, f"items/{item.id}/{TOKEN}-full.png"),
        plant(settings, "elsewhere/" + TOKEN + "-full.webp"),
        plant(settings, f"items/{item.id}/nested/{TOKEN}-full.webp"),
    ]
    run("--min-age-hours", "0")
    assert all(path.exists() for path in others)


@pytest.mark.django_db
def test_an_empty_store_is_fine(settings):
    assert "0 stray photo file(s) removed" in run()
