# The equipment photo bucket. The application stores each photo as two WebP files under
# items/<item id>/ (backend/apps/inventory/AGENTS.md, "Equipment photos") through django-storages with Application Default
# Credentials, and serves them itself, after checking the person's permission, from
# /api/v1/items/<id>/images/<id>/file/. Nothing links to the bucket, so it is private in every way
# Cloud Storage can express:
#
#   - uniform bucket-level access: no per-object ACLs exist, so no object can be made public;
#   - public access prevention enforced: even an IAM grant to allUsers or allAuthenticatedUsers is refused;
#   - no CORS configuration: a browser never talks to the bucket;
#   - two readers, writers and deleters, below: the web service's account and the jobs' account (for
#     one-off commands such as prune_item_images).
locals {
  photo_bucket_name = coalesce(var.photo_bucket_name, "${var.project_id}-${var.name}-photos")
}

resource "google_storage_bucket" "photos" {
  name          = local.photo_bucket_name
  location      = coalesce(var.photo_bucket_location, var.region)
  storage_class = "STANDARD"
  labels        = local.labels

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Never delete a bucket that still holds photos: destroying this resource fails until the bucket is
  # emptied by hand, which is the deliberate step that teardown asks for (README.md).
  force_destroy = false

  # Every overwrite or delete keeps the old file as a noncurrent version for a while, so a photo
  # deleted by mistake (or a bad bulk change) can be brought back. The lifecycle rule below erases the
  # old versions for good after photo_noncurrent_retention_days, so the bucket does not grow for ever.
  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      with_state                 = "ARCHIVED" # noncurrent versions only: the photos in use are never touched
      days_since_noncurrent_time = var.photo_noncurrent_retention_days
    }
  }

  depends_on = [google_project_service.enabled]
}

# The application's account may read, write and delete objects in this bucket, and nothing else in
# it: roles/storage.objectUser holds the object permissions (get, list, create, update, delete) but
# not bucket settings, not IAM and not object ACLs. The role is granted on the bucket, not the
# project, so no other bucket is reachable.
resource "google_storage_bucket_iam_member" "runtime_objects" {
  bucket = google_storage_bucket.photos.name
  role   = "roles/storage.objectUser"
  member = google_service_account.runtime.member
}

# The jobs' account holds the same role on the same bucket, for one reason: a one-off management command
# is an execution of the worker job, and `prune_item_images` (list and delete stray photo files) is one
# (deploy/gcp/README.md). The scheduled worker pass itself never touches a photo.
resource "google_storage_bucket_iam_member" "jobs_objects" {
  bucket = google_storage_bucket.photos.name
  role   = "roles/storage.objectUser"
  member = google_service_account.jobs.member
}
