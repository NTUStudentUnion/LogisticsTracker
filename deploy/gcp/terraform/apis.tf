# Google Cloud APIs the module needs. Everything else in the module depends on this set
# (`depends_on = [google_project_service.enabled]`), so no resource is created before its API is on.
#
# Two of them have to be on before Terraform can enable anything else, so README.md has the operator
# enable them with gcloud first ("Bootstrap"): serviceusage (to enable APIs at all) and
# cloudresourcemanager (to read the project and set project-level IAM). They are listed here as well,
# so that they are managed like the rest and a plan shows if one has been switched off.
locals {
  required_apis = toset([
    "serviceusage.googleapis.com",         # enabling and using APIs (bootstrap)
    "cloudresourcemanager.googleapis.com", # reading the project, project-level IAM (bootstrap)
    "iam.googleapis.com",                  # service accounts, workload identity pools
    "iamcredentials.googleapis.com",       # GitHub's token is exchanged for the deployer account's
    "sts.googleapis.com",                  # the Security Token Service behind workload identity federation
    "run.googleapis.com",                  # Cloud Run: the service and the jobs
    "sqladmin.googleapis.com",             # Cloud SQL, and Cloud Run's built-in connection to it
    "secretmanager.googleapis.com",        # the four secrets
    "artifactregistry.googleapis.com",     # the container image repository
    "cloudscheduler.googleapis.com",       # starts the worker job on its schedule
    "storage.googleapis.com",              # the photo bucket (and the Terraform state bucket)
    "monitoring.googleapis.com",           # the uptime check and the alerts (monitoring.tf, when alert_email is set)
    "logging.googleapis.com",              # the service's logs, and the alert on an email that failed for good
  ])
}

resource "google_project_service" "enabled" {
  for_each = local.required_apis

  service = each.value

  # Leave the APIs on when this module is destroyed: other things in the project (and the state
  # bucket itself) may use them, and switching one off can fail or take its data with it.
  disable_on_destroy = false
}
