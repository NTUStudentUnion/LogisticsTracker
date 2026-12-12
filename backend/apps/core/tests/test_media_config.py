"""Choosing where uploaded media is kept (`config/media.py` and the settings that use it).

The filesystem backend is exercised for real wherever files are stored. Google Cloud Storage cannot
be reached from here, so what is tested is the configuration that selects it and that the real
django-storages class is built from it without contacting Google. Real GCS (and Application Default
Credentials) was NOT exercised.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage, storages
from storages.backends.gcloud import GoogleCloudStorage

from config.media import media_storage

BACKEND = Path(__file__).resolve().parents[3]


def test_the_filesystem_is_the_default_backend():
    assert media_storage("filesystem") == {"BACKEND": "django.core.files.storage.FileSystemStorage"}


def test_gcs_is_configured_from_the_bucket_name_with_private_objects():
    config = media_storage("gcs", "ntusu-photos")
    assert config["BACKEND"] == "storages.backends.gcloud.GoogleCloudStorage"
    options = config["OPTIONS"]
    assert options["bucket_name"] == "ntusu-photos"
    assert options["default_acl"] is None  # never a public ACL
    assert options["credentials"] is None  # Application Default Credentials
    assert not any("public" in str(value).lower() for value in options.values())


def test_gcs_without_a_bucket_is_a_configuration_error():
    with pytest.raises(ImproperlyConfigured, match="GS_BUCKET_NAME"):
        media_storage("gcs", "")


def test_an_unknown_backend_is_a_configuration_error():
    with pytest.raises(ImproperlyConfigured, match="MEDIA_BACKEND"):
        media_storage("s3", "bucket")


def test_gcs_storage_can_be_created_offline_and_is_a_django_storage(settings):
    settings.STORAGES = {**settings.STORAGES, "default": media_storage("gcs", "ntusu-photos")}
    storage = storages["default"]
    assert isinstance(storage, GoogleCloudStorage)
    assert storage.bucket_name == "ntusu-photos"
    assert storage.default_acl is None
    assert storage._client is None  # nothing contacts Google until a file is used


def test_the_test_suite_uses_a_throwaway_directory(settings, tmp_path):
    # Whatever MEDIA_BACKEND says in the environment, tests never reach a real bucket or write
    # into the repository (see `isolate_environment` in the root conftest).
    storage = storages["default"]
    assert isinstance(storage, FileSystemStorage)
    assert Path(storage.location).is_relative_to(tmp_path)


# Settings are evaluated at import time, so each case runs in a fresh interpreter.
def load_settings(**env) -> subprocess.CompletedProcess:
    clean = {k: v for k, v in os.environ.items() if k not in {"DEBUG", "SECRET_KEY"}}
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import config.settings as s; "
            "print(s.STORAGES['default']['BACKEND']); print(s.MEDIA_ROOT)",
        ],
        cwd=BACKEND,
        env={**clean, "DEBUG": "true", "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_settings_default_to_the_filesystem():
    result = load_settings(MEDIA_BACKEND="", MEDIA_ROOT="/data/media")
    assert result.returncode == 0, result.stderr
    backend, root = result.stdout.split()
    assert backend == "django.core.files.storage.FileSystemStorage"
    assert root == "/data/media"


def test_settings_select_gcs_from_the_environment():
    result = load_settings(MEDIA_BACKEND="GCS", GS_BUCKET_NAME="ntusu-photos")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == "storages.backends.gcloud.GoogleCloudStorage"


def test_settings_refuse_gcs_without_a_bucket_and_unknown_backends():
    missing = load_settings(MEDIA_BACKEND="gcs", GS_BUCKET_NAME="")
    assert missing.returncode != 0 and "GS_BUCKET_NAME" in missing.stderr
    unknown = load_settings(MEDIA_BACKEND="ftp")
    assert unknown.returncode != 0 and "MEDIA_BACKEND" in unknown.stderr
