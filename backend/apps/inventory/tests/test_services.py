"""Photo rules at the service layer: limit, positions, reorder, deletion and file clean-up."""

import re
import threading
from pathlib import Path

import pytest
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from apps.audit.models import AuditEntry
from apps.core.exceptions import Conflict, DomainError
from apps.inventory import services
from apps.inventory.images import MAX_IMAGES_PER_ITEM
from apps.inventory.models import Item, ItemImage

KEY = re.compile(r"^items/\d+/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def positions(item) -> list[int]:
    return list(ItemImage.objects.filter(item=item).values_list("position", flat=True))


def ids(item) -> list[int]:
    return list(ItemImage.objects.filter(item=item).values_list("id", flat=True))


# --- Adding ---------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_photos_are_appended_in_order_and_the_first_is_the_cover(item, staff, add_photos):
    photos = add_photos(item, 3)
    assert [p.position for p in photos] == [0, 1, 2]
    assert [p.caption for p in photos] == ["#0", "#1", "#2"]
    assert ids(item) == [p.id for p in photos]


@pytest.mark.django_db
def test_a_photo_stores_two_files_under_server_generated_keys(
    item, add_photos, stored_files, settings
):
    (photo,) = add_photos(item)
    files = stored_files()
    assert sorted(files) == sorted([photo.full_key, photo.thumb_key])
    assert all(KEY.match(name) for name in files)
    assert photo.full_key.endswith("-full.webp") and photo.thumb_key.endswith("-thumb.webp")
    assert photo.full_key.startswith(f"items/{item.id}/")
    assert Path(settings.MEDIA_ROOT, photo.full_key).read_bytes()[:4] == b"RIFF"


@pytest.mark.django_db
def test_the_ninth_photo_is_refused_and_leaves_no_file_behind(
    item, staff, make_image, add_photos, stored_files
):
    add_photos(item, MAX_IMAGES_PER_ITEM)
    assert len(stored_files()) == MAX_IMAGES_PER_ITEM * 2
    with pytest.raises(Conflict) as caught:
        services.add_image(item_id=item.id, user=staff, data=make_image())
    assert caught.value.code == "image_limit"
    assert "8 photos" in caught.value.message
    assert ItemImage.objects.filter(item=item).count() == MAX_IMAGES_PER_ITEM
    assert len(stored_files()) == MAX_IMAGES_PER_ITEM * 2


@pytest.mark.django_db
def test_the_limit_is_per_item(item, staff, make_image, add_photos):
    add_photos(item, MAX_IMAGES_PER_ITEM)
    other = Item.objects.create(
        name="Barrier", owner=item.owner, location=item.location, owned_qty=1
    )
    services.add_image(item_id=other.id, user=staff, data=make_image())
    assert positions(other) == [0]


@pytest.mark.django_db
def test_a_bad_image_changes_nothing(item, staff, add_photos, stored_files):
    add_photos(item, 2)
    before = stored_files()
    with pytest.raises(DomainError):
        services.add_image(item_id=item.id, user=staff, data=b"not an image")
    assert stored_files() == before
    assert positions(item) == [0, 1]


@pytest.mark.django_db
def test_a_missing_item_is_a_404(staff, make_image):
    with pytest.raises(DomainError) as caught:
        services.add_image(item_id=999_999, user=staff, data=make_image())
    assert caught.value.status_code == 404


@pytest.mark.django_db
def test_caption_is_trimmed_and_the_uploader_recorded(item, staff, make_image):
    photo = services.add_image(
        item_id=item.id, user=staff, data=make_image(), caption="  Front view \n"
    )
    photo.refresh_from_db()
    assert photo.caption == "Front view"
    assert photo.uploaded_by == staff


@pytest.mark.django_db
def test_adding_is_audited_against_the_item(item, staff, add_photos):
    (photo,) = add_photos(item)
    entry = AuditEntry.objects.get(action="item.image_added")
    assert (entry.entity_type, entry.entity_id) == ("item", item.id)
    assert entry.actor == staff
    assert entry.changes["image"] == photo.id


@pytest.mark.django_db
def test_files_written_for_a_row_that_fails_to_save_are_removed(
    item, staff, make_image, stored_files, monkeypatch
):
    def boom(self, *args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(ItemImage, "save", boom)
    with pytest.raises(RuntimeError):
        services.add_image(item_id=item.id, user=staff, data=make_image())
    assert stored_files() == []


@pytest.mark.django_db
def test_files_are_removed_when_the_audit_write_fails_after_the_files_were_stored(
    item, staff, make_image, stored_files, monkeypatch
):
    def boom(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("apps.inventory.services.audit.record", boom)
    with pytest.raises(RuntimeError):
        services.add_image(item_id=item.id, user=staff, data=make_image())
    assert stored_files() == []
    assert not ItemImage.objects.exists()  # the savepoint rolled the row back too


@pytest.mark.django_db
def test_a_file_written_but_the_second_write_failing_removes_the_first(
    item, staff, make_image, stored_files, monkeypatch
):
    from apps.inventory import media

    real_save, calls = media.save, []

    def flaky(key, data):
        calls.append(key)
        if len(calls) == 2:
            raise OSError("disk full")
        real_save(key, data)

    monkeypatch.setattr(media, "save", flaky)
    with pytest.raises(OSError, match="disk full"):
        services.add_image(item_id=item.id, user=staff, data=make_image())
    assert stored_files() == []


# --- Locking --------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_the_item_row_is_locked_before_the_limit_is_checked(item, staff, make_image):
    with CaptureQueriesContext(connection) as queries:
        services.add_image(item_id=item.id, user=staff, data=make_image())
    sql = [q["sql"] for q in queries.captured_queries]
    lock = next(i for i, s in enumerate(sql) if "FOR UPDATE" in s and '"inventory_item"' in s)
    count = next(i for i, s in enumerate(sql) if "COUNT(*)" in s and "inventory_itemimage" in s)
    insert = next(i for i, s in enumerate(sql) if s.startswith('INSERT INTO "inventory_itemimage"'))
    assert lock < count < insert


@pytest.mark.django_db(transaction=True)
def test_concurrent_uploads_cannot_exceed_the_limit_or_repeat_a_position(
    item, staff, make_image, add_photos
):
    add_photos(item, MAX_IMAGES_PER_ITEM - 1)
    start = threading.Barrier(4)
    outcomes: list[str] = []

    def upload():
        try:
            start.wait(timeout=10)
            with transaction.atomic():
                services.add_image(item_id=item.id, user=staff, data=make_image())
            outcomes.append("added")
        except Conflict as exc:
            outcomes.append(exc.code)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=upload) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(outcomes) == ["added", "image_limit", "image_limit", "image_limit"]
    assert positions(item) == list(range(MAX_IMAGES_PER_ITEM))


# --- Captions -------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_set_caption_is_audited_only_when_it_changes(item, staff, add_photos):
    (photo,) = add_photos(item)
    services.set_caption(photo, staff, " New caption ")
    services.set_caption(photo, staff, "New caption")
    photo.refresh_from_db()
    assert photo.caption == "New caption"
    entries = AuditEntry.objects.filter(action="item.image_updated")
    assert entries.count() == 1
    assert entries.get().changes["caption"] == ["#0", "New caption"]


@pytest.mark.django_db
def test_a_caption_can_be_cleared(item, staff, add_photos):
    (photo,) = add_photos(item)
    services.set_caption(photo, staff, "")
    photo.refresh_from_db()
    assert photo.caption == ""


# --- Reordering -----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_reorder_sets_the_positions_and_changes_the_cover(item, staff, add_photos):
    a, b, c = add_photos(item, 3)
    result = services.reorder_images(item.id, staff, [c.id, a.id, b.id])
    assert [p.id for p in result] == [c.id, a.id, b.id]
    assert ids(item) == [c.id, a.id, b.id]
    assert positions(item) == [0, 1, 2]
    entry = AuditEntry.objects.get(action="item.images_reordered")
    assert entry.changes["order"] == [[a.id, b.id, c.id], [c.id, a.id, b.id]]


@pytest.mark.django_db
def test_reordering_to_the_same_order_is_a_quiet_no_op(item, staff, add_photos):
    a, b = add_photos(item, 2)
    services.reorder_images(item.id, staff, [a.id, b.id])
    assert not AuditEntry.objects.filter(action="item.images_reordered").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_ids",
    [
        lambda a, b, c: [a, b],  # a photo missing
        lambda a, b, c: [a, b, c, 123456],  # an unknown extra
        lambda a, b, c: [a, a, b],  # duplicated and missing
        lambda a, b, c: [],
    ],
    ids=["missing", "extra", "duplicate", "empty"],
)
def test_reorder_needs_exactly_the_current_set(item, staff, add_photos, make_ids):
    a, b, c = (p.id for p in add_photos(item, 3))
    with pytest.raises(Conflict) as caught:
        services.reorder_images(item.id, staff, make_ids(a, b, c))
    assert caught.value.code == "images_changed"
    assert ids(item) == [a, b, c]


@pytest.mark.django_db
def test_another_items_photo_cannot_be_smuggled_into_a_reorder(item, staff, add_photos):
    other = Item.objects.create(name="Barrier", owner=item.owner, location=item.location)
    (foreign,) = add_photos(other)
    a, _ = (p.id for p in add_photos(item, 2))
    with pytest.raises(Conflict):
        services.reorder_images(item.id, staff, [a, foreign.id])
    assert ItemImage.objects.get(pk=foreign.id).item_id == other.id


# --- Deleting -------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_deleting_removes_both_files_after_commit_and_closes_the_gap(
    item, staff, add_photos, stored_files, django_capture_on_commit_callbacks
):
    a, b, c = add_photos(item, 3)
    with django_capture_on_commit_callbacks(execute=True):
        services.delete_image(b, staff)
    assert ids(item) == [a.id, c.id]
    assert positions(item) == [0, 1]
    assert sorted(stored_files()) == sorted([a.full_key, a.thumb_key, c.full_key, c.thumb_key])
    entry = AuditEntry.objects.get(action="item.image_removed")
    assert entry.changes["image"] == b.id


@pytest.mark.django_db
def test_files_survive_until_the_deletion_commits(
    item, staff, add_photos, stored_files, django_capture_on_commit_callbacks
):
    (photo,) = add_photos(item)
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        services.delete_image(photo, staff)
    assert sorted(stored_files()) == sorted([photo.full_key, photo.thumb_key])  # not yet
    assert len(callbacks) == 1
    callbacks[0]()
    assert stored_files() == []


@pytest.mark.django_db
def test_a_rolled_back_deletion_keeps_its_files(item, staff, add_photos, stored_files):
    (photo,) = add_photos(item)

    class Abort(Exception):
        pass

    with pytest.raises(Abort), transaction.atomic():
        services.delete_image(photo, staff)
        raise Abort
    assert ItemImage.objects.filter(pk=photo.pk).exists()
    assert sorted(stored_files()) == sorted([photo.full_key, photo.thumb_key])


@pytest.mark.django_db
def test_deleting_the_cover_promotes_the_next_photo(item, staff, add_photos):
    a, b = add_photos(item, 2)
    services.delete_image(a, staff)
    assert ItemImage.objects.get(pk=b.id).position == 0


@pytest.mark.django_db
def test_a_photo_already_deleted_is_a_404(item, staff, add_photos):
    (photo,) = add_photos(item)
    stale = ItemImage.objects.get(pk=photo.id)
    services.delete_image(photo, staff)
    with pytest.raises(DomainError) as caught:
        services.delete_image(stale, staff)
    assert caught.value.status_code == 404


@pytest.mark.django_db
def test_deleting_an_item_removes_its_photos_files_too(
    item, add_photos, stored_files, django_capture_on_commit_callbacks
):
    add_photos(item, 3)
    assert len(stored_files()) == 6
    with django_capture_on_commit_callbacks(execute=True):
        item.delete()
    assert stored_files() == []


@pytest.mark.django_db
def test_retired_items_keep_their_photos(item, staff, add_photos, make_image):
    add_photos(item, 2)
    item.is_active = False
    item.save()
    assert ItemImage.objects.filter(item=item).count() == 2
    services.add_image(item_id=item.id, user=staff, data=make_image())  # and may gain more
    assert positions(item) == [0, 1, 2]


# --- Hostile input never reaches a key -----------------------------------------------------------
@pytest.mark.django_db
def test_caption_text_never_becomes_part_of_a_key(item, staff, make_image, stored_files):
    hostile = "../../../etc/passwd/..\\..\\windows.jpg"
    photo = services.add_image(item_id=item.id, user=staff, data=make_image(), caption=hostile)
    assert all(KEY.match(name) for name in stored_files())
    assert "passwd" not in photo.full_key + photo.thumb_key
