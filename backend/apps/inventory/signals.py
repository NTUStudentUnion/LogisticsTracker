"""Keep the media storage in step with the database.

Deleting an `ItemImage` row (directly, or because its item was deleted) removes its stored files,
but only once the transaction that deleted the row commits: if the request is rolled back the row
is still there and must keep its files.
"""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from . import media
from .models import ItemImage


@receiver(post_delete, sender=ItemImage, dispatch_uid="inventory.itemimage_discard_files")
def discard_stored_files(sender, instance: ItemImage, **kwargs) -> None:
    keys = [instance.full_key, instance.thumb_key]
    transaction.on_commit(lambda: media.delete(keys))
