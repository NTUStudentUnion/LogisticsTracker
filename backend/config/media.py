"""Where uploaded media (equipment photos) is stored, chosen by environment.

Kept apart from `settings.py` so the choice can be tested without importing settings. Two
backends sit behind Django's `STORAGES["default"]`, so the rest of the code never knows which:

    filesystem   a directory (`MEDIA_ROOT`), a Docker volume in both Compose stacks. The default.
    gcs          a Google Cloud Storage bucket (`GS_BUCKET_NAME`). Credentials are not settings:
                 they come from Application Default Credentials, i.e. the service account of the
                 Cloud Run service (or `gcloud auth application-default login` locally).

Objects are private in both. Nothing here sets a public ACL, and nothing serves a media URL: photos
leave only through the authenticated API endpoint (see `apps/inventory/api.py`).
"""

from django.core.exceptions import ImproperlyConfigured

FILESYSTEM = "filesystem"
GCS = "gcs"
BACKENDS = (FILESYSTEM, GCS)


def media_storage(backend: str, bucket_name: str = "") -> dict:
    """The `STORAGES["default"]` entry for the chosen backend."""
    if backend == FILESYSTEM:
        # The directory is `settings.MEDIA_ROOT`, which Django reads when the storage is used.
        return {"BACKEND": "django.core.files.storage.FileSystemStorage"}
    if backend == GCS:
        if not bucket_name:
            raise ImproperlyConfigured(
                "MEDIA_BACKEND=gcs needs GS_BUCKET_NAME, the name of the Cloud Storage bucket."
            )
        return {
            "BACKEND": "storages.backends.gcloud.GoogleCloudStorage",
            "OPTIONS": {
                "bucket_name": bucket_name,
                # No per-object ACL: the bucket's own (private, uniform) access control applies.
                "default_acl": None,
                # Credentials stay unset on purpose so Application Default Credentials are used.
                "credentials": None,
            },
        }
    raise ImproperlyConfigured(
        f"MEDIA_BACKEND must be one of {', '.join(BACKENDS)}, not {backend!r}."
    )
