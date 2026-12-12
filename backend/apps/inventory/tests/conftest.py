import io
from pathlib import Path

import pytest
from PIL import Image

from apps.catalog.models import Committee, Location
from apps.inventory.models import Item


@pytest.fixture
def item(seeded):
    return Item.objects.create(
        name="Stanchion",
        owner=Committee.objects.get(is_default_owner=True),
        location=Location.objects.get(name="SU Store Room"),
        owned_qty=20,
    )


@pytest.fixture
def make_image():
    """Build image bytes: `make_image("PNG", size=(40, 30))`. Extra keywords go to Pillow's save."""

    def _make(fmt="JPEG", size=(64, 48), mode="RGB", color=(200, 40, 40), **save) -> bytes:
        out = io.BytesIO()
        Image.new(mode, size, color).save(out, fmt, **save)
        return out.getvalue()

    return _make


@pytest.fixture
def stored_files(settings):
    """Every file currently in the media storage, as paths relative to its root."""

    def _files() -> list[str]:
        root = Path(settings.MEDIA_ROOT)
        if not root.exists():
            return []
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    return _files


@pytest.fixture
def add_photos(staff, make_image):
    """Add `count` photos through the service layer; returns them in order."""
    from apps.inventory import services

    def _add(item, count=1):
        return [
            services.add_image(
                item_id=item.id, user=staff, data=make_image(size=(30 + i, 20)), caption=f"#{i}"
            )
            for i in range(count)
        ]

    return _add
