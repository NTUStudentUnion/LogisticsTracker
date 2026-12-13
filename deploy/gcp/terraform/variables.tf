# Input variables. Every one has a description; the ones without a default are required.
# Copy terraform.tfvars.example to terraform.tfvars (git-ignored) and fill them in.
#
# Variables are grouped by concern, in the order of the files that use them.

# --- Project and naming -------------------------------------------------------------------------

variable "project_id" {
  description = "The Google Cloud project ID (not the number or the display name) that holds everything. A project used for nothing else is recommended: Cloud SQL has no per-instance IAM, so \"roles/cloudsql.client\" on the project is the narrowest grant there is."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a project ID: 6 to 30 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
  }
}

variable "region" {
  description = "The region for Cloud Run, Cloud SQL, Cloud Storage, Artifact Registry and Secret Manager (for example \"asia-southeast1\"). Choose one close to the people who use the site, and one where Cloud Scheduler exists (set scheduler_region if it does not)."
  type        = string
  default     = "asia-southeast1"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "region must look like \"asia-southeast1\"."
  }
}

variable "name" {
  description = "The base name of everything created: the Cloud Run service is called exactly this, the jobs \"NAME-migrate\" and \"NAME-worker\", the Cloud SQL instance \"NAME-db\", the service accounts \"NAME-run\", \"NAME-deploy\" and \"NAME-sched\". At most 20 characters, so that every service account ID fits Google's 30."
  type        = string
  default     = "logistics-tracker"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}[a-z0-9]$", var.name))
    error_message = "name must be 3 to 20 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
  }
}

variable "labels" {
  description = "Extra labels added to every resource that takes labels, on top of app=NAME and managed-by=terraform."
  type        = map(string)
  default     = {}
}

# --- Artifact Registry --------------------------------------------------------------------------

variable "artifact_keep_count" {
  description = "How many of the newest image versions Artifact Registry always keeps, whatever their age. Each deploy pushes one image, so this is the number of recent deploys you can roll back to. The image a revision runs is always among the newest unless more than this many builds were pushed and never deployed since."
  type        = number
  default     = 20

  validation {
    condition     = var.artifact_keep_count >= 5 && var.artifact_keep_count <= 1000 && floor(var.artifact_keep_count) == var.artifact_keep_count
    error_message = "artifact_keep_count must be a whole number from 5 to 1000: fewer than 5 leaves nothing to roll back to."
  }
}

variable "artifact_untagged_retention_days" {
  description = "Untagged image versions (what is left when a tag moves, and the intermediate manifests of a build) older than this many days are deleted, unless they are among the artifact_keep_count newest."
  type        = number
  default     = 7

  validation {
    condition     = var.artifact_untagged_retention_days >= 1 && floor(var.artifact_untagged_retention_days) == var.artifact_untagged_retention_days
    error_message = "artifact_untagged_retention_days must be a whole number of days, at least 1."
  }
}

variable "artifact_max_age_days" {
  description = "Image versions older than this many days are deleted, unless they are among the artifact_keep_count newest. Keep this well above how far back you would ever roll back: a revision whose image has been deleted may be unable to start a new instance."
  type        = number
  default     = 90

  validation {
    condition     = var.artifact_max_age_days >= 14 && floor(var.artifact_max_age_days) == var.artifact_max_age_days
    error_message = "artifact_max_age_days must be a whole number of days, at least 14."
  }
}

variable "artifact_cleanup_dry_run" {
  description = "When true, Artifact Registry only logs what the cleanup policies would delete and deletes nothing. The provider's own default is true; this module sets false so the policies act."
  type        = bool
  default     = false
}
