# The service accounts. One per kind of workload, so that no account can do more than its workload needs.
# The roles each holds are granted beside the resource they protect (the bucket's in storage.tf, a
# secret's in secrets.tf, the Cloud SQL one in database.tf, the pipeline's and the scheduler's in iam.tf);
# the table in README.md lists them all in one place.
#
# Why the web service and the jobs are not one account. The web service is the only workload an
# attacker can reach from the internet, and it never sends mail (it queues it: the worker job delivers
# it), so it must not be able to read the SMTP password; the jobs never sign anyone in, so they must not
# be able to read the Microsoft sign-in certificate. Which secrets a workload is given as environment
# variables is one thing (cloud_run.tf), which it may read through the Secret Manager API is another, and
# only the second is a limit on a compromised container: access is granted to the account, so two
# workloads sharing an account share every secret either of them is allowed.

# The identity of the web service (the Terraform name is `runtime` for historical reasons: it was the one
# account every workload ran as, and renaming it would make Terraform replace it). Cloud Run uses it to
# reach Cloud SQL, to read its secrets, and (through Application Default Credentials, with no key file
# anywhere) to read and write the photo bucket, and, with worker_on_demand, to start the worker job.
resource "google_service_account" "runtime" {
  account_id   = "${var.name}-run"
  display_name = "${var.name}: the web service"
  description  = "Runs the Cloud Run web service. Cloud SQL client, its own secrets (not the SMTP password), its photo bucket, and with worker_on_demand the right to start the worker job."

  depends_on = [google_project_service.enabled]
}

# The identity of the two jobs, `migrate` and `worker`, and so of every one-off management command (those
# run as executions of the worker job). It reads the database password, SECRET_KEY and the SMTP password
# (the worker sends the mail) but not the Microsoft sign-in certificate (nothing a job does signs anyone in),
# and it reaches the photo bucket because a one-off command such as prune_item_images does.
resource "google_service_account" "jobs" {
  account_id   = "${var.name}-jobs"
  display_name = "${var.name}: the migrate and worker jobs"
  description  = "Runs the Cloud Run jobs (migrate, worker, one-off commands). Cloud SQL client, its own secrets (not the Microsoft sign-in certificate), the photo bucket."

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
