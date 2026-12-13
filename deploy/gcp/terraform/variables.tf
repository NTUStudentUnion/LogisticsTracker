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

# --- Cloud SQL for PostgreSQL -------------------------------------------------------------------

variable "database_version" {
  description = "The PostgreSQL major version, as Cloud SQL names it. 17 is what the Compose stacks and CI run, so what is tested is what is deployed. Cloud SQL supports 17 until its community end of life, with extended support after that."
  type        = string
  default     = "POSTGRES_17"

  validation {
    condition     = can(regex("^POSTGRES_(1[4-9]|[2-9][0-9])$", var.database_version))
    error_message = "database_version must look like \"POSTGRES_17\" (14 or newer: Django 6 does not support older)."
  }
}

variable "database_edition" {
  description = "ENTERPRISE or ENTERPRISE_PLUS. PostgreSQL 16 and later default to ENTERPRISE_PLUS, which allows only the db-perf-optimized-N-* tiers and costs several times more, so this module says ENTERPRISE explicitly (the shared-core and db-custom-* tiers need it)."
  type        = string
  default     = "ENTERPRISE"

  validation {
    condition     = contains(["ENTERPRISE", "ENTERPRISE_PLUS"], var.database_edition)
    error_message = "database_edition must be ENTERPRISE or ENTERPRISE_PLUS."
  }
}

variable "database_tier" {
  description = <<-EOT
    The Cloud SQL machine type. The tier sets the instance's memory, and the memory sets PostgreSQL's
    max_connections (25 for db-f1-micro, 50 for db-g1-small, 100 from 3.75 GB), which max_instances is
    checked against (see "Database connections" in README.md).
      db-g1-small      1 vCPU shared, 1.7 GB. The default: cheap, and room for 4 Cloud Run instances.
      db-f1-micro      1 vCPU shared, 0.6 GB. Cheapest; room for 1 Cloud Run instance.
      db-custom-1-3840 1 vCPU, 3.75 GB. The smallest dedicated-core tier: use it for anything you rely on.
    Google documents the shared-core types as "designed to provide low-cost test and development
    instances only" and does not cover them by the Cloud SQL SLA (a plan prints a warning).
    ENTERPRISE_PLUS needs a db-perf-optimized-N-* tier.
  EOT
  type        = string
  default     = "db-g1-small"

  validation {
    condition     = can(regex("^db-[a-zA-Z0-9-]+$", var.database_tier))
    error_message = "database_tier must be a Cloud SQL tier such as \"db-g1-small\" or \"db-custom-1-3840\"."
  }
}

variable "database_availability_type" {
  description = "ZONAL (one zone, restarts on maintenance) or REGIONAL (a standby in another zone, automatic failover, about twice the price). REGIONAL needs a dedicated-core tier, not a shared-core one."
  type        = string
  default     = "ZONAL"

  validation {
    condition     = contains(["ZONAL", "REGIONAL"], var.database_availability_type)
    error_message = "database_availability_type must be ZONAL or REGIONAL."
  }
}

variable "database_disk_size_gb" {
  description = "The starting size of the SSD in GB (10 is the least). The application keeps photos in Cloud Storage, so the database stays small; the disk grows by itself up to database_disk_autoresize_limit_gb and never shrinks."
  type        = number
  default     = 10

  validation {
    condition     = var.database_disk_size_gb >= 10 && floor(var.database_disk_size_gb) == var.database_disk_size_gb
    error_message = "database_disk_size_gb must be a whole number of GB, at least 10."
  }
}

variable "database_disk_autoresize_limit_gb" {
  description = "The size past which the disk stops growing, in GB. 0 means no limit. A full disk takes the instance offline, so a limit protects the bill and costs availability: set it well above what the data needs."
  type        = number
  default     = 50

  validation {
    condition     = var.database_disk_autoresize_limit_gb == 0 || (var.database_disk_autoresize_limit_gb >= var.database_disk_size_gb && floor(var.database_disk_autoresize_limit_gb) == var.database_disk_autoresize_limit_gb)
    error_message = "database_disk_autoresize_limit_gb must be 0 (no limit) or a whole number of GB no smaller than database_disk_size_gb."
  }
}

variable "database_backup_start_time" {
  description = "When the daily automated backup window opens, as HH:MM in UTC. The default, 18:00, is 02:00 in Singapore."
  type        = string
  default     = "18:00"

  validation {
    condition     = can(regex("^([01][0-9]|2[0-3]):[0-5][0-9]$", var.database_backup_start_time))
    error_message = "database_backup_start_time must be HH:MM, 24-hour, in UTC."
  }
}

variable "database_retained_backups" {
  description = "How many automated daily backups to keep (the oldest is deleted when a new one is taken)."
  type        = number
  default     = 14

  validation {
    condition     = var.database_retained_backups >= 1 && var.database_retained_backups <= 365 && floor(var.database_retained_backups) == var.database_retained_backups
    error_message = "database_retained_backups must be a whole number from 1 to 365."
  }
}

variable "database_pitr_retention_days" {
  description = "How many days of write-ahead log to keep for point-in-time recovery. You can restore to any moment inside this window. 1 to 7 on the Enterprise edition."
  type        = number
  default     = 7

  validation {
    condition     = var.database_pitr_retention_days >= 1 && var.database_pitr_retention_days <= 35 && floor(var.database_pitr_retention_days) == var.database_pitr_retention_days
    error_message = "database_pitr_retention_days must be a whole number from 1 to 7 (Enterprise) or 35 (Enterprise Plus)."
  }
}

variable "database_final_backup_retention_days" {
  description = "When the instance is deleted, take one last backup and keep it this many days (1 to 365), and keep the automated backups that exist. 0 turns the final backup off. This is the safety net behind teardown; deletion protection is the first one."
  type        = number
  default     = 30

  validation {
    condition     = var.database_final_backup_retention_days >= 0 && var.database_final_backup_retention_days <= 365 && floor(var.database_final_backup_retention_days) == var.database_final_backup_retention_days
    error_message = "database_final_backup_retention_days must be a whole number from 0 to 365."
  }
}

variable "database_maintenance_day" {
  description = "The day of the week Cloud SQL may apply updates and restart the instance (about a minute), 1 = Monday to 7 = Sunday."
  type        = number
  default     = 7

  validation {
    condition     = var.database_maintenance_day >= 1 && var.database_maintenance_day <= 7 && floor(var.database_maintenance_day) == var.database_maintenance_day
    error_message = "database_maintenance_day must be a whole number from 1 (Monday) to 7 (Sunday)."
  }
}

variable "database_maintenance_hour" {
  description = "The hour (0 to 23, UTC) the one-hour maintenance window opens. The default, 19, is 03:00 in Singapore."
  type        = number
  default     = 19

  validation {
    condition     = var.database_maintenance_hour >= 0 && var.database_maintenance_hour <= 23 && floor(var.database_maintenance_hour) == var.database_maintenance_hour
    error_message = "database_maintenance_hour must be a whole number from 0 to 23."
  }
}

variable "database_maintenance_track" {
  description = "How early maintenance reaches this instance: \"canary\" (first), \"stable\" (two weeks later) or \"week5\"."
  type        = string
  default     = "stable"

  validation {
    condition     = contains(["canary", "stable", "week5"], var.database_maintenance_track)
    error_message = "database_maintenance_track must be canary, stable or week5."
  }
}

variable "database_flags" {
  description = "Extra PostgreSQL flags (name = value, both strings). If you set max_connections here, the connection check in cloud_run.tf uses it instead of the tier's default."
  type        = map(string)
  default     = {}
}

variable "database_ssl_mode" {
  description = "Which connections the instance accepts. ENCRYPTED_ONLY refuses any that is not TLS. Cloud Run's built-in connection is the Cloud SQL connector, which Google documents as always encrypted and verified whatever this is set to, and the application talks to the connector over a local unix socket, so this costs nothing."
  type        = string
  default     = "ENCRYPTED_ONLY"

  validation {
    condition     = contains(["ALLOW_UNENCRYPTED_AND_ENCRYPTED", "ENCRYPTED_ONLY", "TRUSTED_CLIENT_CERTIFICATE_REQUIRED"], var.database_ssl_mode)
    error_message = "database_ssl_mode must be ALLOW_UNENCRYPTED_AND_ENCRYPTED, ENCRYPTED_ONLY or TRUSTED_CLIENT_CERTIFICATE_REQUIRED."
  }
}

variable "database_connector_enforcement" {
  description = "REQUIRED makes the instance refuse any connection that does not come through a Cloud SQL connector or the Auth Proxy. NOT_REQUIRED (the default) is just as closed in practice, because the instance has no authorized networks, so the only way in is the connector either way; REQUIRED is a second lock. It is not the default because Google does not document that Cloud Run's built-in connection works with it: turn it on after the first successful deploy and check /api/health still answers 200 (README.md, \"Database\")."
  type        = string
  default     = "NOT_REQUIRED"

  validation {
    condition     = contains(["REQUIRED", "NOT_REQUIRED"], var.database_connector_enforcement)
    error_message = "database_connector_enforcement must be REQUIRED or NOT_REQUIRED."
  }
}

variable "database_name" {
  description = "The name of the PostgreSQL database the application uses."
  type        = string
  default     = "logistics"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,62}$", var.database_name))
    error_message = "database_name must be lower-case letters, digits and underscores, starting with a letter."
  }
}

variable "database_user" {
  description = "The PostgreSQL user the application connects as. Its password is generated, kept in Secret Manager and given to Cloud Run as DB_PASSWORD."
  type        = string
  default     = "logistics_app"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,62}$", var.database_user)) && !contains(["postgres", "root", "cloudsqlsuperuser"], var.database_user)
    error_message = "database_user must be lower-case letters, digits and underscores, starting with a letter, and not \"postgres\", \"root\" or \"cloudsqlsuperuser\"."
  }
}

variable "deletion_protection" {
  description = "Refuse to delete the Cloud SQL instance and the Cloud Run service and jobs: Terraform will not destroy them, and Cloud SQL itself refuses a deletion from the console, gcloud or the API. To tear down, set this to false and apply, then destroy (README.md, \"Teardown\")."
  type        = bool
  default     = true
}

# --- Cloud Storage (equipment photos) ----------------------------------------------------------

variable "photo_bucket_name" {
  description = "The name of the photo bucket. Bucket names are global, so the default \"PROJECT_ID-NAME-photos\" is used when this is null."
  type        = string
  default     = null

  validation {
    condition     = var.photo_bucket_name == null || can(regex("^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$", coalesce(var.photo_bucket_name, "x")))
    error_message = "photo_bucket_name must be a valid bucket name: 3 to 63 lower-case letters, digits, dots, underscores and hyphens, starting and ending with a letter or digit."
  }
}

variable "photo_bucket_location" {
  description = "Where the photo bucket lives: a region, or a multi-region such as \"ASIA\". Null means var.region, next to the service."
  type        = string
  default     = null
}

variable "photo_noncurrent_retention_days" {
  description = "The bucket keeps every version of a photo file. When the application deletes or replaces one, the old version becomes noncurrent and is erased for good this many days later. That is the window in which a deleted photo can be brought back (README.md, \"Photos\"). Cloud Storage's own soft delete (7 days by default) comes on top."
  type        = number
  default     = 30

  validation {
    condition     = var.photo_noncurrent_retention_days >= 1 && floor(var.photo_noncurrent_retention_days) == var.photo_noncurrent_retention_days
    error_message = "photo_noncurrent_retention_days must be a whole number of days, at least 1."
  }
}

# --- Secrets ------------------------------------------------------------------------------------

variable "microsoft_secret_placeholder" {
  description = "Put a placeholder in the first version of the Microsoft client secret, so that Cloud Run can start before you have added the real value (a revision cannot reference a secret that has no versions). Add the real value with `gcloud secrets versions add`, then set this to false and apply, so Terraform never recreates the placeholder as the newest version. Never set it to false before the real value exists."
  type        = bool
  default     = true
}
