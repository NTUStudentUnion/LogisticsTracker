"""Item photo business rules. Views call these; they do the validation, locking and audit.

The item row is the lock for everything that changes its photos (add, delete, reorder), taken
before any photo row is touched, so two people acting at once can neither exceed the limit nor end
up with the same position. Failures raise `DomainError`/`Conflict`, which the API turns into a
400/409 and rolls back.

Files and rows must not drift apart:

* a row that is deleted takes its files with it, once the deletion commits (`signals.py`);
* files written for a row that then fails to save (or whose transaction rolls back inside this
  module) are removed straight away, and so is a file that a storage created but then failed to
  finish writing (`media.save` removes that one itself).
"""

from collections.abc import Sequence

from django.db import transaction
from django.db.models import Max

from apps import audit
from apps.core.exceptions import Conflict, DomainError

from . import images, media
from .models import Item, ItemImage


def _lock_item(item_id: int) -> Item:
    try:
        return Item.objects.select_for_update(of=("self",)).get(pk=item_id)
    except Item.DoesNotExist:
        raise DomainError(
            "That item no longer exists.", code="not_found", status_code=404
        ) from None


def _renumber(item: Item) -> None:
    """Close gaps so positions are 0, 1, 2, ... in the current order."""
    rows = list(ItemImage.objects.filter(item=item).order_by("position", "id"))
    changed = []
    for index, row in enumerate(rows):
        if row.position != index:
            row.position = index
            changed.append(row)
    if changed:
        ItemImage.objects.bulk_update(changed, ["position"])


def add_image(*, item_id: int, user, data: bytes, caption: str = "") -> ItemImage:
    """Validate and store an uploaded photo at the end of the item's photos."""
    # The slow part (decoding) happens before the item is locked, so others are not kept waiting.
    processed = images.process_upload(data)

    with transaction.atomic():
        item = _lock_item(item_id)
        existing = ItemImage.objects.filter(item=item)
        if existing.count() >= images.MAX_IMAGES_PER_ITEM:
            raise Conflict(
                f"{item.name} already has {images.MAX_IMAGES_PER_ITEM} photos, which is the most "
                "an item can have. Delete one to add another.",
                code="image_limit",
            )
        last = existing.aggregate(last=Max("position"))["last"]
        image = ItemImage(
            item=item,
            caption=caption.strip(),
            position=0 if last is None else last + 1,
            width=processed.width,
            height=processed.height,
            uploaded_by=user if getattr(user, "pk", None) else None,
        )
        # The files whose `media.save` has returned. A save that fails part-way removes its own file
        # before it raises (it may have created one, even half of one, that this list never hears
        # of), so whichever step fails below, every file this attempt created ends up removed.
        written: list[str] = []
        try:
            for key, blob in ((image.full_key, processed.full), (image.thumb_key, processed.thumb)):
                media.save(key, blob)
                written.append(key)
            image.save()
            audit.record(
                user,
                "item.image_added",
                item,
                f"Added a photo to {item.name}",
                {"image": image.pk, "position": image.position, "caption": image.caption},
            )
        except BaseException:
            media.delete(written)
            raise
    return image


@transaction.atomic
def set_caption(image: ItemImage, user, caption: str) -> ItemImage:
    caption = caption.strip()
    # Re-read under a row lock: someone else may have changed or deleted it since it was loaded.
    image = (
        ItemImage.objects.select_related("item")
        .select_for_update(of=("self",))
        .filter(pk=image.pk)
        .first()
    )
    if image is None:
        raise DomainError("That photo no longer exists.", code="not_found", status_code=404)
    if caption != image.caption:
        before = image.caption
        image.caption = caption
        image.save(update_fields=["caption", "updated_at"])
        audit.record(
            user,
            "item.image_updated",
            image.item,
            f"Changed a photo caption on {image.item.name}",
            {"image": image.pk, "caption": [before, caption]},
        )
    return image


@transaction.atomic
def delete_image(image: ItemImage, user) -> None:
    item = _lock_item(image.item_id)
    # Re-read under the lock: someone else may have deleted it while we waited.
    image = ItemImage.objects.filter(pk=image.pk, item=item).first()
    if image is None:
        raise DomainError("That photo no longer exists.", code="not_found", status_code=404)
    image_id, position, caption = image.pk, image.position, image.caption
    image.delete()  # its files are removed when this transaction commits (signals.py)
    _renumber(item)
    audit.record(
        user,
        "item.image_removed",
        item,
        f"Removed a photo from {item.name}",
        {"image": image_id, "position": position, "caption": caption},
    )


@transaction.atomic
def reorder_images(item_id: int, user, ordered_ids: Sequence[int]) -> list[ItemImage]:
    """Put the photos in the given order. `ordered_ids` must name every photo of the item once."""
    item = _lock_item(item_id)
    current = list(ItemImage.objects.filter(item=item).order_by("position", "id"))
    by_id = {row.pk: row for row in current}
    if len(set(ordered_ids)) != len(ordered_ids) or set(ordered_ids) != set(by_id):
        raise Conflict(
            "The photos on this item have changed. Reload the page and try again.",
            code="images_changed",
        )
    before = [row.pk for row in current]
    if list(ordered_ids) == before:
        return current
    reordered = [by_id[pk] for pk in ordered_ids]
    for index, row in enumerate(reordered):
        row.position = index
    ItemImage.objects.bulk_update(reordered, ["position"])
    audit.record(
        user,
        "item.images_reordered",
        item,
        f"Reordered the photos of {item.name}",
        {"order": [before, list(ordered_ids)]},
    )
    return reordered
