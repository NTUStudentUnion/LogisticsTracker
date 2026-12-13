# The service accounts. One per job, so that no account has more than its one job needs. The
# roles each holds are granted beside the resource they protect (the bucket's in storage.tf, a secret's
# in secrets.tf, the Cloud SQL one in database.tf, the pipeline's and the scheduler's in iam.tf); the
# table in README.md lists them all in one place.

# The identity the application runs as: the web service, the migrate job and the worker job.
# Cloud Run uses it to reach Cloud SQL, to read its secrets, and (through Application Default
# Credentials, with no key file anywhere) to read and write the photo bucket.
resource "google_service_account" "runtime" {
  account_id   = "${var.name}-run"
  display_name = "${var.name}: the identity the application runs as"
  description  = "Runs the Cloud Run service and jobs. Cloud SQL client, its own secrets, its photo bucket."

  depends_on = [google_project_service.enabled]
}
