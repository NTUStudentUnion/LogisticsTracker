import io
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import Role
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
def make_user_without_inventory(make_user):
    """Signed in and active, but holding no inventory permission at all."""
    Role.objects.create(name="Loans only", permissions=["loans.view"])
    return make_user("nobody@example.com", role="Loans only")


@pytest.fixture
def viewer(make_user):
    return make_user("viewer@example.com", role="Viewer")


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
def post_image(api_client, make_image):
    """POST a photo to an item as `user`; the file is a valid JPEG unless `data` is given."""

    def _post(user, item, data=None, name="photo.jpg", content_type="image/jpeg", **fields):
        upload = SimpleUploadedFile(
            name, data if data is not None else make_image(), content_type=content_type
        )
        return api_client(user).post(
            f"/api/v1/items/{item.id}/images/", {"file": upload, **fields}, format="multipart"
        )

    return _post


@pytest.fixture
def browser_session():
    """A signed-in browser with CSRF checks ON, as production runs.

    `api_client` uses `force_authenticate`, which skips authentication and with it the CSRF check,
    and Django's test client turns the check off by default. This one behaves like the SPA: a real
    session cookie, the `csrftoken` cookie primed by a first request, and the token to send back in
    `X-CSRFToken`. `browser_session(user)` returns `(client, csrf_token)`."""

    def _session(user):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(user)
        client.get("/api/auth/me")  # primes the csrftoken cookie, as the SPA does on load
        return client, client.cookies["csrftoken"].value

    return _session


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
