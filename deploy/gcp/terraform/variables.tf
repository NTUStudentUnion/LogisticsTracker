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
  description = "The base name of everything created: the Cloud Run service is called exactly this, the jobs \"NAME-migrate\" and \"NAME-worker\", the Cloud SQL instance \"NAME-db\" (unless database_instance_name says otherwise), the service accounts \"NAME-run\", \"NAME-deploy\" and \"NAME-sched\". At most 20 characters, so that every service account ID fits Google's 30."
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
  description = "The PostgreSQL major version, as Cloud SQL names it. 18 is what the Compose stacks and CI run, so what is tested is what is deployed. Cloud SQL supports it until its community end of life, with extended support after that."
  type        = string
  default     = "POSTGRES_18"

  validation {
    condition     = can(regex("^POSTGRES_(1[4-9]|[2-9][0-9])$", var.database_version))
    error_message = "database_version must look like \"POSTGRES_18\" (14 or newer: Django 6 does not support older)."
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
      db-f1-micro      1 vCPU shared, 0.6 GB. The default: the cheapest. Only 25 connections, so the defaults for
                       gunicorn_workers (1), gunicorn_threads (2) and max_instances (3) are sized for it
                       (2 x 3 x 2 + 12 = 24). With 2 workers x 4 threads it carries no instance at all.
      db-g1-small      1 vCPU shared, 1.7 GB. Room for 2 instances at 2 workers x 4 threads (9 at 1 x 2).
      db-custom-1-3840 1 vCPU, 3.75 GB. The smallest dedicated-core tier: use it for anything you rely on
                       (5 instances at 2 x 4, 22 at 1 x 2).
    (Instances are counted for two revisions at once, which is what a release runs.)
    Google documents the shared-core types as "designed to provide low-cost test and development
    instances only" and does not cover them by the Cloud SQL SLA (a plan prints a warning).
    ENTERPRISE_PLUS needs a db-perf-optimized-N-* tier.
  EOT
  type        = string
  default     = "db-f1-micro"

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
  description = "The hour (0 to 23, UTC) the one-hour maintenance window opens. With day 7 (Sunday), the default hour 19 is Monday 03:00 in Singapore."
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

variable "database_instance_name" {
  description = "The name of the Cloud SQL instance. Null (the default) means \"NAME-db\", so that everything keeps one prefix; set it to give the instance a name of its own while the service, the jobs and the accounts keep theirs. Cloud SQL refuses to reuse a deleted instance's name for about a week, and the name is part of the connection string (PROJECT:REGION:INSTANCE), so changing it later replaces the instance: do not."
  type        = string
  default     = null

  validation {
    condition     = var.database_instance_name == null || can(regex("^[a-z][a-z0-9-]{0,96}[a-z0-9]$", coalesce(var.database_instance_name, "x")))
    error_message = "database_instance_name must be 2 to 98 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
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

variable "smtp_secret_placeholder" {
  description = "Put a placeholder in the first version of the SMTP password secret, for the same reason as microsoft_secret_placeholder: a revision cannot reference a secret that has no versions. Add the real SMTP password with `gcloud secrets versions add`, then set this to false and apply. Never set it to false before the real value exists. Only email_transport = \"smtp\" uses the secret; with \"graph\" it stays a placeholder and does no harm. While the secret still holds the placeholder the SMTP server refuses every message, and a message is marked failed for good after six refusals (see smtp_username)."
  type        = bool
  default     = true

  validation {
    condition     = var.email_transport != "smtp" || var.smtp_secret_placeholder || var.smtp_username != ""
    error_message = "smtp_secret_placeholder = false says the real SMTP password is in the secret, which only works with a user name: set smtp_username as well."
  }
}

variable "microsoft_secret_placeholder" {
  description = "Put a placeholder in the first version of the Microsoft client secret, so that Cloud Run can start before you have added the real value (a revision cannot reference a secret that has no versions). Add the real value with `gcloud secrets versions add`, then set this to false and apply, so Terraform never recreates the placeholder as the newest version. Never set it to false before the real value exists."
  type        = bool
  default     = true
}

# --- Cloud Run: the web service ----------------------------------------------------------------

variable "placeholder_image" {
  description = <<-EOT
    The image the service and both jobs are created with. The deploy pipeline, not Terraform, owns
    the image from then on (the resources ignore changes to it), so this is only what runs until the
    first pipeline run. The default is Google's public "hello" container: it listens on $PORT and
    answers 200 on every path, so the startup probe passes with it, which the application image's
    real /api/health could not before it exists. (The jobs run it too, and their commands fail on it:
    that is expected until the first deploy, see README.md.)
  EOT
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "allow_public_access" {
  description = "Let anyone on the internet reach the service (roles/run.invoker for allUsers). The application signs people in itself, with Microsoft, so this is normally true. With false only identities you grant roles/run.invoker can call it, and the Deploy workflow as shipped cannot release (its smoke tests send no identity token, so Cloud Run answers them 403): a plan warns about it, and README.md (\"Limits to know\") says why it was not built. An organization policy that restricts sharing to your own domain refuses the allUsers grant, which false gets past."
  type        = bool
  default     = true
}

variable "min_instances" {
  description = "Instances kept running when there is no traffic. 0 (the default) costs nothing idle and means the first request after a quiet spell waits for a cold start (several seconds: Django starts, then connects to the database). 1 removes that wait for the price of one instance's idle time."
  type        = number
  default     = 0

  validation {
    condition     = var.min_instances >= 0 && floor(var.min_instances) == var.min_instances
    error_message = "min_instances must be a whole number, 0 or more."
  }
}

variable "max_instances" {
  description = "The most instances Cloud Run will start, for each revision (the limit is per revision, and a release runs two at once: the one that serves and the new one, whose instances and connections overlap until Cloud Run retires the old ones). Every instance can hold gunicorn_workers x gunicorn_threads database connections, so this is limited by the Cloud SQL tier's max_connections: the plan fails if 2 x max_instances x (workers x threads) + 2 (the jobs) + 10 (headroom) exceeds it (README.md, \"Database connections\"). 3 is what the default tier (db-f1-micro, 25 connections) carries at the default 1 worker x 2 threads."
  type        = number
  default     = 3

  validation {
    condition     = var.max_instances >= 1 && floor(var.max_instances) == var.max_instances && var.max_instances >= var.min_instances
    error_message = "max_instances must be a whole number, at least 1 and at least min_instances."
  }
}

variable "gunicorn_workers" {
  description = "Worker processes in each instance (WEB_CONCURRENCY). Each can decode one photo at a time, up to about 425 MB at the 40-megapixel limit, so this and memory move together: the plan fails if memory cannot hold them. 1 is the default because the default database tier (db-f1-micro) allows only 25 connections (see max_instances); 2 is what the image itself defaults to and was sized and tested for, and needs a bigger tier."
  type        = number
  default     = 1

  validation {
    condition     = var.gunicorn_workers >= 1 && var.gunicorn_workers <= 8 && floor(var.gunicorn_workers) == var.gunicorn_workers
    error_message = "gunicorn_workers must be a whole number from 1 to 8."
  }
}

variable "gunicorn_threads" {
  description = "Threads in each worker (GUNICORN_THREADS). Each thread holds one database connection and one request, so workers x threads is also the request concurrency Cloud Run is told to send an instance (2 by default; the image itself defaults to 2 x 4 = 8), which keeps Cloud Run from queueing work the instance cannot start."
  type        = number
  default     = 2

  validation {
    condition     = var.gunicorn_threads >= 1 && var.gunicorn_threads <= 16 && floor(var.gunicorn_threads) == var.gunicorn_threads
    error_message = "gunicorn_threads must be a whole number from 1 to 16."
  }
}

variable "cpu" {
  description = "vCPUs for each web instance: 1, 2, 4, 6 or 8. One is enough for the default 2 concurrent requests an instance (the work is mostly waiting for the database and Cloud Storage), and Cloud Run only sends more than one request at a time to an instance with at least one."
  type        = string
  default     = "1"

  validation {
    condition     = contains(["1", "2", "4", "6", "8"], var.cpu)
    error_message = "cpu must be \"1\", \"2\", \"4\", \"6\" or \"8\"."
  }
}

variable "memory" {
  description = "Memory for each web instance, for example \"2Gi\" or \"1536Mi\". 2Gi is recommended and 1Gi (what two workers' worst-case photo decoding just fits) is the least: the plan fails below what gunicorn_workers need. Uploads are held in memory too, as /tmp is an in-memory file system on Cloud Run."
  type        = string
  default     = "2Gi"

  validation {
    condition     = can(regex("^[0-9]+(Mi|Gi)$", var.memory)) && (endswith(var.memory, "Gi") ? tonumber(trimsuffix(var.memory, "Gi")) * 1024 : tonumber(trimsuffix(var.memory, "Mi"))) >= 512
    error_message = "memory must be a whole number of Mi or Gi, at least 512Mi (for example \"2Gi\")."
  }
}

variable "cpu_always_allocated" {
  description = "Instance-based billing: give each instance CPU for as long as it runs, not only while it handles a request. Cloud SQL's guide recommends it for connection pools, which do work between requests; this application checks a connection before reusing it (CONN_HEALTH_CHECKS), so the default, request-based billing (false), is safe and cheaper when idle."
  type        = bool
  default     = false
}

variable "startup_cpu_boost" {
  description = "Give a starting instance extra CPU until it is ready, which shortens a cold start. Free of any per-request cost."
  type        = bool
  default     = true
}

variable "request_timeout_seconds" {
  description = "How long Cloud Run lets one request run, from 120 to 3600 seconds (never less than gunicorn's own 120-second timeout, so that gunicorn, not Cloud Run, ends a stuck request). The slowest legitimate request is a 10 MB photo upload over a slow connection."
  type        = number
  default     = 300

  validation {
    condition     = var.request_timeout_seconds >= 120 && var.request_timeout_seconds <= 3600 && floor(var.request_timeout_seconds) == var.request_timeout_seconds
    error_message = "request_timeout_seconds must be a whole number from 120 to 3600."
  }
}

variable "execution_environment" {
  description = "EXECUTION_ENVIRONMENT_GEN2 (a full Linux kernel, like the Docker images this was tested in; a slower cold start for some services) or EXECUTION_ENVIRONMENT_GEN1 (a gVisor sandbox, faster to start, with emulated system calls). Only the web service has the choice: Cloud Run jobs always run on the second generation."
  type        = string
  default     = "EXECUTION_ENVIRONMENT_GEN2"

  validation {
    condition     = contains(["EXECUTION_ENVIRONMENT_GEN1", "EXECUTION_ENVIRONMENT_GEN2"], var.execution_environment)
    error_message = "execution_environment must be EXECUTION_ENVIRONMENT_GEN1 or EXECUTION_ENVIRONMENT_GEN2."
  }
}

variable "health_check_path" {
  description = "The path of the startup probe. /api/health asks the database too, so a revision whose database connection does not work never takes traffic. It is not /healthz: Cloud Run reserves some paths that end in z."
  type        = string
  default     = "/api/health"

  validation {
    condition     = startswith(var.health_check_path, "/") && !endswith(var.health_check_path, "z")
    error_message = "health_check_path must start with / and must not end in z (Cloud Run reserves some such paths)."
  }
}

variable "liveness_check_path" {
  description = "The path of the liveness probe, which restarts an instance that stops answering. /api/live answers without touching the database, so a database outage cannot make Cloud Run restart every healthy instance, and the application answers it whatever Host the probe sends (any other path, / included, is a 400 for a Host that is not in ALLOWED_HOSTS, and Cloud Run does not document the Host of its probes). It is not /healthz: Cloud Run reserves some paths that end in z."
  type        = string
  default     = "/api/live"

  validation {
    condition     = startswith(var.liveness_check_path, "/") && !endswith(var.liveness_check_path, "z")
    error_message = "liveness_check_path must start with / and must not end in z (Cloud Run reserves some such paths)."
  }
}

variable "candidate_tag" {
  description = "The Cloud Run traffic tag the pipeline gives the new revision for its smoke test, which reaches it at https://TAG---NAME-PROJECTNUMBER.REGION.run.app. That host is added to ALLOWED_HOSTS (without it Django answers the smoke test with 400), so the pipeline must use this tag (the output GCP_CANDIDATE_TAG)."
  type        = string
  default     = "candidate"

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,22}[a-z0-9])?$", var.candidate_tag))
    error_message = "candidate_tag must be 1 to 24 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
  }
}

# --- The public address -------------------------------------------------------------------------

variable "public_base_url" {
  description = "The address people type, with https:// and no path or trailing slash (PUBLIC_BASE_URL). Null (the default) means the service's own run.app address, which is known before the service exists (https://NAME-PROJECTNUMBER.REGION.run.app). Set it to override, for example for a load balancer's address. ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS follow it."
  type        = string
  default     = null

  validation {
    condition     = var.public_base_url == null || can(regex("^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?$", coalesce(var.public_base_url, "x")))
    error_message = "public_base_url must be an https:// address with a host name only: no port, path or trailing slash."
  }
}

variable "custom_domain" {
  description = "A domain name to serve the site on, for example \"logistics.example.edu.sg\", as the public address (unless public_base_url is set). Null means the run.app address. Setting it only changes the settings the application is given; Cloud Run does not answer for the domain until you map it: create_domain_mapping, or a load balancer (README.md, \"Custom domain\")."
  type        = string
  default     = null

  validation {
    condition     = var.custom_domain == null || can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,}$", coalesce(var.custom_domain, "x")))
    error_message = "custom_domain must be a lower-case domain name such as logistics.example.edu.sg."
  }
}

variable "create_domain_mapping" {
  description = "Create a Cloud Run domain mapping for custom_domain. Domain mappings are a preview feature of Cloud Run with limits (only some regions, extra latency, no IAP or CDN): read the notes in README.md first. The domain must already be verified for the account that runs Terraform. The DNS records to create come out as the dns_records output."
  type        = bool
  default     = false

  validation {
    condition     = !var.create_domain_mapping || var.custom_domain != null
    error_message = "create_domain_mapping needs custom_domain."
  }
}

variable "extra_allowed_hosts" {
  description = "Host names to add to ALLOWED_HOSTS besides the public address, the run.app address and the candidate tag's address, which are always there. A leading dot allows the name and every subdomain."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for host in var.extra_allowed_hosts : can(regex("^\\.?[a-z0-9]([a-z0-9.-]*[a-z0-9])?$", host))])
    error_message = "Every extra_allowed_hosts entry must be a lower-case host name, optionally with a leading dot."
  }
}

# --- Application settings (plain environment variables) ----------------------------------------

variable "microsoft_tenant_id" {
  description = "The Entra directory (tenant) ID (MS_TENANT_ID). Not a secret. It must name your own directory: \"common\", \"organizations\" and \"consumers\" are refused, because the application refuses to start with them. Blank until the app registration exists: Microsoft sign-in stays off until the tenant ID, the client ID and the client secret are all set."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]*$", var.microsoft_tenant_id))
    error_message = "microsoft_tenant_id must be a directory ID or domain, with no spaces."
  }

  # The application refuses to start under one of these aliases (backend/config/settings.py), so a plan
  # that allowed one would create a revision that never becomes ready. Blank stays allowed: the first
  # apply has no Microsoft settings yet.
  validation {
    condition     = !contains(["common", "organizations", "consumers"], lower(trimspace(var.microsoft_tenant_id)))
    error_message = "microsoft_tenant_id must be your own directory (tenant) ID or domain, not \"common\", \"organizations\" or \"consumers\". Those let an account from any Microsoft directory sign in, and sign-in matches an invitation by the email claims in the token, which only your own directory controls (anyone could make a tenant of their own and give an account an invitee's address). The application refuses to start with them. Leave it blank until the app registration exists."
  }
}

variable "microsoft_client_id" {
  description = "The Entra app registration's application (client) ID (MS_CLIENT_ID). Not a secret. Register the redirect URI from the microsoft_redirect_uri output on the app registration."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]*$", var.microsoft_client_id))
    error_message = "microsoft_client_id must be an application ID, with no spaces."
  }
}

variable "email_from_name" {
  description = "The display name on the application's emails (EMAIL_FROM_NAME)."
  type        = string
  default     = "NTUSU Logistics Tracker"
}

variable "email_transport" {
  description = "How the application sends email (EMAIL_TRANSPORT). \"graph\" (the default): Microsoft Graph sendMail as a mailbox in the tenant, using the sign-in app registration with the Mail.Send application permission. \"smtp\": any SMTP server, for example Amazon SES's SMTP interface (email-smtp.REGION.amazonaws.com): needs smtp_host and smtp_username, and the SMTP password in the secret NAME-smtp-password. Sign-in is Microsoft either way."
  type        = string
  default     = "graph"

  validation {
    condition     = contains(["graph", "smtp"], var.email_transport)
    error_message = "email_transport must be \"graph\" or \"smtp\"."
  }
}

variable "smtp_host" {
  description = "The SMTP server (SMTP_HOST), for email_transport = \"smtp\". For Amazon SES it is email-smtp.REGION.amazonaws.com, in the region where the sending identity is verified."
  type        = string
  default     = ""

  validation {
    condition     = var.email_transport != "smtp" || var.smtp_host != ""
    error_message = "email_transport = \"smtp\" needs smtp_host."
  }

  validation {
    condition     = can(regex("^[A-Za-z0-9.-]*$", var.smtp_host))
    error_message = "smtp_host must be a host name, with no scheme, port or spaces."
  }
}

variable "smtp_port" {
  description = "The SMTP port (SMTP_PORT). 587 with STARTTLS, which the application uses (SMTP_USE_TLS defaults to true), works with Amazon SES."
  type        = number
  default     = 587

  validation {
    condition     = var.smtp_port >= 1 && var.smtp_port <= 65535 && floor(var.smtp_port) == var.smtp_port
    error_message = "smtp_port must be a whole number from 1 to 65535."
  }
}

variable "smtp_username" {
  description = "The SMTP user name (SMTP_USER). Not a secret. For Amazon SES it is the access key ID of the IAM user made for sending (the matching SMTP password goes in the secret NAME-smtp-password). Email does NOT stay off while this is blank or the secret still holds its placeholder: the application connects without logging in (or with the wrong password), the SMTP server refuses each message, and after six attempts a message is marked failed for good and is only sent again by a manual retry from the outbox. So set the user name and put the real password in the secret before anyone can use the application."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._@+-]*$", var.smtp_username))
    error_message = "smtp_username must have no spaces or unusual characters."
  }
}

variable "email_from_address" {
  description = "The sender address (EMAIL_FROM_ADDRESS). With email_transport = \"graph\": a mailbox in the tenant, which the app registration's Mail.Send application permission may send as. With \"smtp\": an address the SMTP service may send as (for Amazon SES, one on a verified domain or a verified address). Blank until you have one: email stays off."
  type        = string
  default     = ""

  validation {
    condition     = var.email_from_address == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.email_from_address))
    error_message = "email_from_address must be blank or an email address."
  }
}

variable "initial_admin_email" {
  description = "The email address invited as the first administrator when the migrate job finds no administrator (INITIAL_ADMIN_EMAIL). That person signs in with Microsoft and invites everyone else."
  type        = string
  default     = ""

  validation {
    condition     = var.initial_admin_email == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.initial_admin_email))
    error_message = "initial_admin_email must be blank or an email address."
  }
}

variable "enable_django_admin" {
  description = "Serve the Django admin at /django-admin/ (ENABLE_ADMIN). Leave it false. It is the break-glass way back in when nobody can sign in with Microsoft and the jobs in deploy/gcp/README.md (\"If nobody can sign in\") cannot help: set it to true, apply, run the Deploy workflow so a revision with it takes traffic, create an administrator with a password, fix the problem, then set it to false and deploy again."
  type        = bool
  default     = false
}

variable "mcp_enabled" {
  description = "Serve the AI assistant endpoint at /api/mcp (MCP_ENABLED). False answers 404 to everyone; keys stay valid and work again when it is true."
  type        = bool
  default     = true
}

variable "mcp_rate_limit_per_minute" {
  description = "Requests per person per minute at /api/mcp, all of a person's access keys together (MCP_RATE_LIMIT_PER_MINUTE); 0 turns the limit off. It is counted in the database (apps/mcp/ratelimit.py), so every instance shares it and a restart does not reset it. It is a fixed one-minute window, so a burst of up to twice this figure is possible across a boundary: a backstop against a looping assistant, not a quota."
  type        = number
  default     = 120

  validation {
    condition     = var.mcp_rate_limit_per_minute >= 0 && floor(var.mcp_rate_limit_per_minute) == var.mcp_rate_limit_per_minute
    error_message = "mcp_rate_limit_per_minute must be a whole number, 0 or more."
  }
}

# --- Monitoring -----------------------------------------------------------------------------------

variable "alert_email" {
  description = "Where alerts are emailed. Blank (the default) creates no monitoring at all. Set it and the module adds an uptime check on /api/health, an alert when the site stops answering, an alert when a worker execution fails, and an alert when an email has failed for good (monitoring.tf). Turn it on after the first deploy has worked: before that the placeholder worker image fails every scheduled run, and the custom domain may not have its certificate yet, so the alerts would only be noise."
  type        = string
  default     = ""

  validation {
    condition     = var.alert_email == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be blank or an email address."
  }
}

variable "uptime_check_host" {
  description = "The host name the uptime check asks (only used with alert_email). Null, the default, is the public address (the custom domain when there is one). While a custom domain's certificate is still being issued (up to a day), set it to the run.app host so the check does not fail for that reason, then set it back to null."
  type        = string
  default     = null

  validation {
    condition     = var.uptime_check_host == null || can(regex("^[A-Za-z0-9.-]+$", coalesce(var.uptime_check_host, "x")))
    error_message = "uptime_check_host must be a host name, with no scheme, path or port."
  }
}

# --- Cloud Run jobs and Cloud Scheduler -----------------------------------------------------------

variable "jobs_cpu" {
  description = "vCPUs for the migrate and worker jobs."
  type        = string
  default     = "1"

  validation {
    condition     = contains(["1", "2", "4", "6", "8"], var.jobs_cpu)
    error_message = "jobs_cpu must be \"1\", \"2\", \"4\", \"6\" or \"8\"."
  }
}

variable "jobs_memory" {
  description = "Memory for the migrate and worker jobs. Neither decodes photos, so this is Django and its imports; the second generation (all jobs run on it) needs at least 512Mi."
  type        = string
  default     = "512Mi"

  validation {
    condition     = can(regex("^[0-9]+(Mi|Gi)$", var.jobs_memory)) && (endswith(var.jobs_memory, "Gi") ? tonumber(trimsuffix(var.jobs_memory, "Gi")) * 1024 : tonumber(trimsuffix(var.jobs_memory, "Mi"))) >= 512
    error_message = "jobs_memory must be a whole number of Mi or Gi, at least 512Mi."
  }
}

variable "migrate_job_timeout_seconds" {
  description = "How long the migrate job may run before Cloud Run stops it (60 to 86400). Each migration is one database transaction, so a job that is stopped leaves the schema as it was; but a long data migration needs more than the default 15 minutes."
  type        = number
  default     = 900

  validation {
    condition     = var.migrate_job_timeout_seconds >= 60 && var.migrate_job_timeout_seconds <= 86400 && floor(var.migrate_job_timeout_seconds) == var.migrate_job_timeout_seconds
    error_message = "migrate_job_timeout_seconds must be a whole number from 60 to 86400."
  }
}

variable "worker_job_timeout_seconds" {
  description = "How long one worker pass may run before Cloud Run stops it (60 to 86400). A pass is the due scheduled jobs and at most 50 emails, normally a few seconds; one that is cut off stops after the item in hand and the next minute's pass does the rest."
  type        = number
  default     = 300

  validation {
    condition     = var.worker_job_timeout_seconds >= 60 && var.worker_job_timeout_seconds <= 86400 && floor(var.worker_job_timeout_seconds) == var.worker_job_timeout_seconds
    error_message = "worker_job_timeout_seconds must be a whole number from 60 to 86400."
  }
}

variable "worker_schedule" {
  description = "How often Cloud Scheduler starts a worker pass, in cron format. Every minute (the default) is the shortest Scheduler allows, and is what the reminder and email delivery timing assumes. Passes may overlap; the code makes that safe."
  type        = string
  default     = "* * * * *"
}

variable "worker_schedule_enabled" {
  description = "Whether Cloud Scheduler is running the worker job. True is right once the application image is deployed. Until then the job runs the placeholder image and every execution fails (expected, harmless); set this to false for the first apply to avoid the noise, and true again after the first deploy. Forgetting to turn it back on means no email is ever sent, so the default is true."
  type        = bool
  default     = true
}

variable "worker_on_demand" {
  description = "Start the worker job as soon as the application queues an email, instead of waiting for the next scheduled pass: the web service asks Cloud Run to run the job (WORKER_TRIGGER_JOB) and the mail leaves in seconds. Grants the runtime account roles/run.invoker on the worker job only (it can start the job, not change its arguments). The scheduled pass stays as the safety net for retries, the hourly reminders and the weekly digest, so with this on, worker_schedule can be slow (for example every 15 minutes). If the call fails nothing is lost: the mail waits for the scheduled pass."
  type        = bool
  default     = false
}

variable "scheduler_region" {
  description = "The region of the Cloud Scheduler job, if Cloud Scheduler is not available in var.region. It need not match the Cloud Run region. Null means var.region."
  type        = string
  default     = null
}

# --- GitHub Actions (Workload Identity Federation) -----------------------------------------------

variable "github_repository" {
  description = "The GitHub repository whose Actions workflows may deploy, as OWNER/NAME, spelt exactly as GitHub spells it (case matters: it is compared with the repository claim in the workflow's token). Only workflows in this repository can use the deploy service account, and only under the branch and environment rules below. No default, on purpose: nothing here knows your repository."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like OWNER/NAME, with letters, digits, dots, hyphens and underscores only."
  }
}

variable "github_repository_id" {
  description = "The repository's numeric ID (`gh api repos/OWNER/NAME --jq .id`). Strongly recommended, not required: a plan warns while it is null. A name can be reused: if the repository is renamed or deleted, someone else could create one with the old name, push to its main branch and declare the environment, and then satisfy every other part of the condition. The ID never is reused, so with it set a repository that merely has the same name is refused. Null leaves the name as the only check on which repository it is (it is optional so that the bootstrap does not depend on the repository existing)."
  type        = string
  default     = null

  validation {
    condition     = var.github_repository_id == null || can(regex("^[0-9]+$", coalesce(var.github_repository_id, "x")))
    error_message = "github_repository_id must be digits only, for example 123456789. Get it with: gh api repos/OWNER/NAME --jq .id"
  }
}

variable "github_branch" {
  description = "Only workflow runs on this branch may deploy (the token's ref must be refs/heads/BRANCH). A run on any other branch, a pull request or a tag is refused by Google before it gets a credential. Null drops this rule; github_environment must then be set."
  type        = string
  default     = "main"

  validation {
    condition     = var.github_branch == null || can(regex("^[A-Za-z0-9._/-]+$", coalesce(var.github_branch, "x")))
    error_message = "github_branch must be a branch name with letters, digits, dots, hyphens, underscores and slashes only (not refs/heads/...)."
  }
}

variable "github_environment" {
  description = "Only jobs that declare this GitHub environment (`environment: production` in the workflow) may deploy. It is added to the branch rule, not an alternative to it: both must hold. It lets you put protections on the deployment in GitHub (required reviewers, a deployment-branch rule) and have Google enforce that they were not skipped. Null drops this rule; github_branch must then be set."
  type        = string
  default     = "production"

  validation {
    condition     = var.github_environment == null || can(regex("^[A-Za-z0-9._-]+$", coalesce(var.github_environment, "x")))
    error_message = "github_environment must be an environment name with letters, digits, dots, hyphens and underscores only."
  }

  validation {
    condition     = var.github_environment != null || var.github_branch != null
    error_message = "Set github_branch or github_environment (or both): a repository alone would let any branch, pull request or fork-triggered run deploy."
  }
}

variable "workload_identity_pool_id" {
  description = "The ID of the Workload Identity pool: 4 to 32 lower-case letters, digits and hyphens, starting and ending with a letter or digit, and not starting with gcp- (Google reserves that prefix). Pool IDs are global to the project and, once deleted, cannot be reused for 30 days (the pool can be restored instead). Share one pool between applications in a project by leaving this alone and giving each its own provider id."
  type        = string
  default     = "github"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,30}[a-z0-9]$", var.workload_identity_pool_id))
    error_message = "workload_identity_pool_id must be 4 to 32 characters: lower-case letters, digits and hyphens, starting and ending with a letter or digit."
  }

  validation {
    condition     = !can(regex("^gcp-", var.workload_identity_pool_id))
    error_message = "workload_identity_pool_id must not start with \"gcp-\": Google reserves that prefix for its own pools and refuses it."
  }
}

variable "workload_identity_provider_id" {
  description = "The ID of the provider inside the pool (the GitHub Actions identity provider). Same rules (including no gcp- prefix) and 30-day reuse delay as the pool."
  type        = string
  default     = "github-actions"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,30}[a-z0-9]$", var.workload_identity_provider_id))
    error_message = "workload_identity_provider_id must be 4 to 32 characters: lower-case letters, digits and hyphens, starting and ending with a letter or digit."
  }

  validation {
    condition     = !can(regex("^gcp-", var.workload_identity_provider_id))
    error_message = "workload_identity_provider_id must not start with \"gcp-\": Google reserves that prefix for its own providers and refuses it."
  }
}
