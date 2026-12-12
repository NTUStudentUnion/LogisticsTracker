"""Photo storage behind the Django storage API, beyond the plain filesystem.

The filesystem backend is exercised for real everywhere else in this app's tests, and the settings
that choose a backend are tested in `apps/core/tests/test_media_config.py`. Google Cloud Storage
cannot be reached from here, so its path is covered here two ways: django-storages' real
`GoogleCloudStorage` class running against an in-memory stand-in for the bucket, and Django's own
in-memory storage proving the code does not care which backend it is given. Real GCS (and
Application Default Credentials) was NOT exercised.
"""

import pytest
from django.core.files.storage import InMemoryStorage, storages
from google.cloud.exceptions import NotFound
from storages.backends.gcloud import GoogleCloudStorage

from apps.inventory import media, services
from apps.inventory.models import ItemImage

FAKE_GCS = "apps.inventory.tests.test_media_storage.FakeGoogleCloudStorage"


# --- The real GCS storage class against an in-memory bucket ------------------------------
class FakeBlob:
    def __init__(self, name, bucket, chunk_size=None):
        self.name, self.bucket = name, bucket

    @property
    def size(self):
        return len(self.bucket.objects[self.name])

    def upload_from_file(self, file, rewind=False, size=None, content_type=None, **kwargs):
        if rewind:
            file.seek(0)
        assert kwargs.get("predefined_acl") is None  # nothing public is ever requested
        self.bucket.objects[self.name] = file.read()
        self.bucket.content_types[self.name] = content_type

    def download_to_file(self, file, **kwargs):
        file.write(self.bucket.objects[self.name])


class FakeBucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str | None] = {}

    def get_blob(self, name, chunk_size=None):
        return FakeBlob(name, self) if name in self.objects else None

    def delete_blob(self, name, retry=None):
        if name not in self.objects:
            raise NotFound(name)
        del self.objects[name]


class FakeGoogleCloudStorage(GoogleCloudStorage):
    """django-storages' real GoogleCloudStorage with only the network edge (the bucket) replaced."""

    shared_bucket = FakeBucket()

    @property
    def bucket(self):
        return self.shared_bucket


@pytest.fixture
def fake_gcs(settings, monkeypatch):
    monkeypatch.setattr("storages.backends.gcloud.Blob", FakeBlob)
    monkeypatch.setattr(FakeGoogleCloudStorage, "shared_bucket", FakeBucket())
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": FAKE_GCS, "OPTIONS": {"bucket_name": "ntusu-photos"}},
    }
    return FakeGoogleCloudStorage.shared_bucket


@pytest.mark.django_db
def test_photos_round_trip_through_the_gcs_storage_class(
    item, staff, make_image, fake_gcs, api_client, django_capture_on_commit_callbacks
):
    photo = services.add_image(item_id=item.id, user=staff, data=make_image(), caption="Front")
    assert sorted(fake_gcs.objects) == sorted([photo.full_key, photo.thumb_key])
    assert set(fake_gcs.content_types.values()) == {"image/webp"}
    assert all(blob[:4] == b"RIFF" for blob in fake_gcs.objects.values())

    # The authenticated endpoint streams from the bucket exactly as it does from a directory.
    url = f"/api/v1/items/{item.id}/images/{photo.id}/file/?size=full"
    response = api_client(staff).get(url)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == fake_gcs.objects[photo.full_key]
    assert response["Content-Type"] == "image/webp"

    with django_capture_on_commit_callbacks(execute=True):
        services.delete_image(photo, staff)
    assert fake_gcs.objects == {}


@pytest.mark.django_db
def test_a_file_missing_from_the_bucket_is_a_404(item, staff, make_image, fake_gcs, api_client):
    photo = services.add_image(item_id=item.id, user=staff, data=make_image())
    del fake_gcs.objects[photo.thumb_key]
    response = api_client(staff).get(f"/api/v1/items/{item.id}/images/{photo.id}/file/")
    assert response.status_code == 404
    assert response.json()["code"] == "file_missing"


@pytest.mark.django_db
def test_a_failed_save_to_the_bucket_leaves_nothing_behind(
    item, staff, make_image, fake_gcs, monkeypatch
):
    real = FakeBlob.upload_from_file
    calls = []

    def flaky(self, *args, **kwargs):
        calls.append(self.name)
        if len(calls) == 2:
            raise ConnectionError("bucket unreachable")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(FakeBlob, "upload_from_file", flaky)
    with pytest.raises(ConnectionError):
        services.add_image(item_id=item.id, user=staff, data=make_image())
    assert fake_gcs.objects == {}
    assert not ItemImage.objects.exists()


@pytest.mark.django_db
def test_deleting_a_missing_object_is_not_an_error(fake_gcs):
    media.delete(["items/1/does-not-exist-full.webp"])  # NotFound is swallowed by the backend


# --- Any Django storage works ---------------------------------------------------------------------
@pytest.mark.django_db
def test_an_in_memory_storage_works_the_same_way(
    item, staff, make_image, settings, django_capture_on_commit_callbacks
):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    }
    storage = storages["default"]
    assert isinstance(storage, InMemoryStorage)
    photo = services.add_image(item_id=item.id, user=staff, data=make_image())
    assert storage.exists(photo.full_key) and storage.exists(photo.thumb_key)
    with media.open_for_reading(photo.thumb_key) as stored:
        assert stored.read(4) == b"RIFF"
    with django_capture_on_commit_callbacks(execute=True):
        services.delete_image(photo, staff)
    assert not storage.exists(photo.full_key) and not storage.exists(photo.thumb_key)


def test_a_name_collision_is_refused_not_silently_renamed(settings):
    key = "items/1/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa-full.webp"
    media.save(key, b"first")
    with pytest.raises(FileExistsError):
        media.save(key, b"second")
    with media.open_for_reading(key) as stored:
        assert stored.read() == b"first"
