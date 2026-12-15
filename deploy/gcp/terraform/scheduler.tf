# The worker. The application's emails and scheduled jobs (due-soon and overdue reminders, storage
# removal reminders, the weekly digest, delivery of the email outbox) are done by `run_worker`; on a
# server it loops for ever, but Cloud Run has no process that runs for ever without a request, so here
# Cloud Scheduler starts the worker Cloud Run job (one pass, `run_worker --once`) on `worker_schedule`
# (every minute by default; every 15 minutes when worker_on_demand has the web service start it as well).
#
# The call is the Cloud Run Admin API's `jobs.run`, made with an OAuth access token for the scheduler
# service account (an OIDC token is for calling your own services, not Google APIs). The scheduler
# service agent that Cloud Scheduler itself runs as is created by Google when the API is enabled; it
# needs no role here, because it is the service account in `oauth_token` that makes the call.

locals {
  scheduler_region = coalesce(var.scheduler_region, var.region)
}

# The scheduler account may start this job: roles/run.invoker holds run.jobs.run (and run.routes.invoke,
# which is useless for a job) and nothing that reads or changes anything. Granted on the job, not the
# project, so it cannot start the migrate job, which would run migrations at a time nobody chose.
resource "google_cloud_run_v2_job_iam_member" "scheduler_runs_worker" {
  project  = google_cloud_run_v2_job.worker.project
  location = google_cloud_run_v2_job.worker.location
  name     = google_cloud_run_v2_job.worker.name
  role     = "roles/run.invoker"
  member   = google_service_account.scheduler.member
}

# With worker_on_demand the web service starts the worker itself, as soon as it has queued an email
# (apps/notifications/trigger.py), by the same call, as the web service's account (not the jobs' one). The same role on the same single
# job: it can start the worker and nothing else (it cannot override the job's arguments, which is what
# `run.jobs.runWithOverrides` in roles/run.developer would allow, and it cannot start the migrate job).
resource "google_cloud_run_v2_job_iam_member" "runtime_runs_worker" {
  count = var.worker_on_demand ? 1 : 0

  project  = google_cloud_run_v2_job.worker.project
  location = google_cloud_run_v2_job.worker.location
  name     = google_cloud_run_v2_job.worker.name
  role     = "roles/run.invoker"
  member   = google_service_account.runtime.member
}

resource "google_cloud_scheduler_job" "worker" {
  name        = "${var.name}-worker"
  description = "Runs one pass of the worker (scheduled jobs and the email outbox)."
  region      = local.scheduler_region

  schedule  = var.worker_schedule
  time_zone = "Etc/UTC"
  paused    = !var.worker_schedule_enabled

  # `jobs.run` answers as soon as the execution has been created, so this is long enough. No retries:
  # the next scheduled run is the retry, and a retry of a call that did start the job would start a second pass.
  attempt_deadline = "60s"

  retry_config {
    retry_count = 0
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${google_cloud_run_v2_job.worker.location}/jobs/${google_cloud_run_v2_job.worker.name}:run"
    body        = base64encode("{}")
    headers = {
      "Content-Type" = "application/json"
    }

    oauth_token {
      service_account_email = google_service_account.scheduler.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [google_project_service.enabled, google_cloud_run_v2_job_iam_member.scheduler_runs_worker]
}
