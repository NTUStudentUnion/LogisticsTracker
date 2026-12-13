provider "google" {
  project = var.project_id
  region  = var.region

  # Bill and meter API calls to this project instead of whatever project the caller's credentials
  # came from (a person's `gcloud auth application-default login` carries no project of its own).
  # It needs the Service Usage API, which the bootstrap step enables first (README.md).
  user_project_override = true
  billing_project       = var.project_id
}

provider "random" {}

provider "time" {}
