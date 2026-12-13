data "google_project" "this" {
  project_id = var.project_id

  depends_on = [google_project_service.enabled]
}

locals {
  project_number = data.google_project.this.number

  # Names. The service is called exactly `name`; the jobs and the database add a suffix.
  service_name     = var.name
  migrate_job_name = "${var.name}-migrate"
  worker_job_name  = "${var.name}-worker"

  labels = merge({ app = var.name, managed-by = "terraform" }, var.labels)
}
