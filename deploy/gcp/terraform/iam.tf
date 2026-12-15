# The deploy pipeline's identity and everything it may do. The web and jobs accounts' roles are beside what
# they protect (database.tf, secrets.tf, storage.tf) and the scheduler's is in scheduler.tf; README.md
# lists every role of every account in one table, with the reason for each.
#
# Nothing here grants an owner, editor or admin role, and nothing is granted on the project that can be
# granted on a resource.

# What the Deploy workflow runs as. It builds nothing on Google: it pushes an image, then updates the
# service and the jobs to it.
resource "google_service_account" "deployer" {
  account_id   = "${var.name}-deploy"
  display_name = "${var.name}: the deploy pipeline"
  description  = "Impersonated by GitHub Actions (Workload Identity Federation) to push the image and roll out Cloud Run."

  depends_on = [google_project_service.enabled]
}

# GitHub may become the deploy account, and only a workflow of the one repository (the principalSet
# names it; the provider's attribute condition adds the branch and environment). This is the binding
# that makes the whole federation useful, and the only way into the account: it has no key.
resource "google_service_account_iam_member" "deployer_impersonated_by_github" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

# Push images, to this one repository.
resource "google_artifact_registry_repository_iam_member" "deployer_pushes_images" {
  project    = google_artifact_registry_repository.images.project
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.deployer.member
}

# Update the service (a new revision, its traffic and tag) and the two jobs (their image, and running
# them). roles/run.developer is Google's role for deploying a container: it can create and update
# revisions and run jobs, and it cannot change who may call the service (no setIamPolicy), so the
# pipeline cannot make the service private or public, or grant itself anything. It is granted on each
# resource, not the project, so it reaches no other service or job.
resource "google_cloud_run_v2_service_iam_member" "deployer_updates_service" {
  project  = google_cloud_run_v2_service.app.project
  location = google_cloud_run_v2_service.app.location
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.developer"
  member   = google_service_account.deployer.member
}

resource "google_cloud_run_v2_job_iam_member" "deployer_updates_jobs" {
  for_each = {
    migrate = google_cloud_run_v2_job.migrate
    worker  = google_cloud_run_v2_job.worker
  }

  project  = each.value.project
  location = each.value.location
  name     = each.value.name
  role     = "roles/run.developer"
  member   = google_service_account.deployer.member
}

# Cloud Run only lets an identity deploy a revision that runs as a service account if that identity may
# act as the account. This grants "act as" on the two accounts the pipeline deploys as (the web service's,
# and the jobs'), and on no other: the scheduler's account runs nothing, so the pipeline never needs it.
resource "google_service_account_iam_member" "deployer_acts_as_runtime" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

resource "google_service_account_iam_member" "deployer_acts_as_jobs" {
  service_account_id = google_service_account.jobs.name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

# Deliberately NOT granted to the deployer:
#   - any Secret Manager role: it never reads or sets a secret (Cloud Run checks that the account each
#     workload runs as can read that workload's secrets when a revision is created);
#   - Cloud SQL, Cloud Storage or Scheduler roles: the pipeline touches none of them;
#   - roles/serviceusage.serviceUsageConsumer: only a deploy straight from source needs it, and this
#     pipeline deploys an image it has already pushed;
#   - roles/run.admin: its extra, setIamPolicy, is exactly what a pipeline should not have.
# Cloud Run's own service agent reads the image from Artifact Registry (it has that access to
# repositories in the same project automatically), so neither the web nor the jobs account needs a registry role.
