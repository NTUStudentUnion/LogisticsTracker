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

# The identity Cloud Scheduler uses to start the worker job, on its schedule. It can start that one job
# and nothing else (the grant is in scheduler.tf).
resource "google_service_account" "scheduler" {
  account_id   = "${var.name}-sched"
  display_name = "${var.name}: starts the worker job"
  description  = "Used by Cloud Scheduler to run the worker Cloud Run job. Nothing else."

  depends_on = [google_project_service.enabled]
}
