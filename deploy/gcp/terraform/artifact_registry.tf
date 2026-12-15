# The container image repository. The pipeline pushes one image per deploy, tagged with the full
# commit SHA, and the service and both jobs run it.
resource "google_artifact_registry_repository" "images" {
  repository_id = var.name
  location      = var.region
  format        = "DOCKER"
  description   = "LogisticsTracker application images, one per deploy, tagged with the commit SHA."
  labels        = local.labels

  # Cleanup. The three policies are read together, and a KEEP policy always wins over a DELETE one:
  #   - the newest `artifact_keep_count` versions are never deleted, whatever their age;
  #   - an untagged version older than `artifact_untagged_retention_days` is deleted;
  #   - any version older than `artifact_max_age_days` is deleted.
  # (The three numbers are locals in settings.tf.)
  # Without this the repository (billed by size) grows by one image per deploy for ever.
  cleanup_policy_dry_run = local.artifact_cleanup_dry_run

  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = local.artifact_keep_count
    }
  }

  cleanup_policies {
    id     = "delete-untagged"
    action = "DELETE"
    condition {
      tag_state  = "UNTAGGED"
      older_than = "${local.artifact_untagged_retention_days * 86400}s"
    }
  }

  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      tag_state  = "ANY"
      older_than = "${local.artifact_max_age_days * 86400}s"
    }
  }

  depends_on = [google_project_service.enabled]
}
