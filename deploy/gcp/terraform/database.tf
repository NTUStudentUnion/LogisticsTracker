# Cloud SQL for PostgreSQL.
#
# The instance has a public IPv4 address and NO authorized networks, so nothing on the internet can
# open a connection to it. The only way in is a Cloud SQL connector: Cloud Run's built-in connection
# (the application reaches it through the unix socket /cloudsql/PROJECT:REGION:NAME), or the Cloud SQL
# Auth Proxy for an operator, both of which need the caller to hold roles/cloudsql.client. That is why
# there is no VPC connector, Direct VPC egress or private IP here: they would add a network to run,
# a connector or egress to pay for, and a private-services range to allocate, for an instance that is
# already closed to everything but IAM-checked, TLS-encrypted connections.

locals {
  database_instance_name = coalesce(var.database_instance_name, "${var.name}-db")

  # What Cloud SQL calls an instance's connection name, and where Cloud Run mounts its socket.
  database_connection_name = "${var.project_id}:${var.region}:${local.database_instance_name}"
  database_socket_dir      = "/cloudsql/${local.database_connection_name}"

  database_is_shared_core = contains(["db-f1-micro", "db-g1-small"], var.database_tier)

  # The tier's memory in MB, which is what PostgreSQL's default max_connections is chosen from.
  # (Google documents 0.614 GB for db-f1-micro and 1.7 GB for db-g1-small; a db-custom-V-M tier has M MB
  # and a db-perf-optimized-N-V tier has 8 GB a vCPU.) Null for a tier this does not know: the
  # connection check then asks for max_connections to be set in database_flags.
  database_tier_memory_mb = (
    var.database_tier == "db-f1-micro" ? 614 :
    var.database_tier == "db-g1-small" ? 1700 :
    can(regex("^db-custom-[0-9]+-[0-9]+$", var.database_tier)) ? tonumber(regex("^db-custom-[0-9]+-([0-9]+)$", var.database_tier)[0]) :
    can(regex("^db-perf-optimized-N-[0-9]+$", var.database_tier)) ? tonumber(regex("^db-perf-optimized-N-([0-9]+)$", var.database_tier)[0]) * 8 * 1024 :
    null
  )

  # max_connections by memory, from "Cloud SQL for PostgreSQL flags" (tiny ~0.5 GB: 25; small ~1.7 GB:
  # 50; 3.75 to under 6 GB: 100; 6 to 7.5: 200; 7.5 to 15: 400; 15 to 30: 500; 30 to 60: 600; 60 to
  # 120: 800; 120 and up: 1000).
  database_default_max_connections = (
    local.database_tier_memory_mb == null ? null :
    local.database_tier_memory_mb < 1024 ? 25 :
    local.database_tier_memory_mb < 3840 ? 50 :
    local.database_tier_memory_mb < 6144 ? 100 :
    local.database_tier_memory_mb < 7680 ? 200 :
    local.database_tier_memory_mb < 15360 ? 400 :
    local.database_tier_memory_mb < 30720 ? 500 :
    local.database_tier_memory_mb < 61440 ? 600 :
    local.database_tier_memory_mb < 122880 ? 800 :
    1000
  )

  # The number the connection budget in cloud_run.tf is checked against: a max_connections flag the
  # operator set, else the tier's default.
  database_max_connections = (
    contains(keys(var.database_flags), "max_connections")
    ? tonumber(var.database_flags["max_connections"])
    : local.database_default_max_connections
  )
}

check "database_tier_is_not_shared_core" {
  assert {
    condition     = !local.database_is_shared_core
    error_message = "database_tier ${var.database_tier} is a shared-core type. Google describes these as \"designed to provide low-cost test and development instances only\" and does not cover them by the Cloud SQL SLA. db-f1-micro is the cheap default (25 connections, 0.6 GB); use db-custom-1-3840 or larger for a site people depend on (README.md, \"Cost\")."
  }
}

resource "google_sql_database_instance" "main" {
  name             = local.database_instance_name
  region           = var.region
  database_version = var.database_version

  # Two locks, as both are cheap: Terraform refuses to destroy the instance, and Cloud SQL refuses
  # to delete it from anywhere (settings.deletion_protection_enabled).
  deletion_protection = var.deletion_protection

  settings {
    tier              = var.database_tier
    edition           = var.database_edition
    availability_type = var.database_availability_type
    user_labels       = local.labels

    deletion_protection_enabled = var.deletion_protection

    # Keep the automated backups, and take a final one, when the instance is deleted.
    retain_backups_on_delete = true
    dynamic "final_backup_config" {
      for_each = var.database_final_backup_retention_days > 0 ? [1] : []
      content {
        enabled        = true
        retention_days = var.database_final_backup_retention_days
      }
    }

    disk_type             = "PD_SSD"
    disk_size             = var.database_disk_size_gb
    disk_autoresize       = true
    disk_autoresize_limit = var.database_disk_autoresize_limit_gb

    ip_configuration {
      ipv4_enabled = true
      ssl_mode     = var.database_ssl_mode
      # No authorized_networks block, on purpose: an empty list means no address on the internet may
      # connect directly. Do not add one; see the comment at the top of this file.
    }
    connector_enforcement = var.database_connector_enforcement

    backup_configuration {
      enabled                        = true
      start_time                     = var.database_backup_start_time
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = var.database_pitr_retention_days

      backup_retention_settings {
        retained_backups = var.database_retained_backups
        retention_unit   = "COUNT"
      }
    }

    maintenance_window {
      day          = var.database_maintenance_day
      hour         = var.database_maintenance_hour
      update_track = var.database_maintenance_track
    }

    dynamic "database_flags" {
      for_each = var.database_flags
      content {
        name  = database_flags.key
        value = database_flags.value
      }
    }
  }

  lifecycle {
    # The disk grows by itself (disk_autoresize), and Terraform must not read that as drift and
    # try to shrink it back, which the API refuses and the provider answers by replacing the instance.
    ignore_changes = [settings[0].disk_size]

    precondition {
      condition     = var.database_edition == "ENTERPRISE_PLUS" ? startswith(var.database_tier, "db-perf-optimized-") : !startswith(var.database_tier, "db-perf-optimized-")
      error_message = "database_edition ${var.database_edition} does not take the tier ${var.database_tier}: ENTERPRISE_PLUS takes only db-perf-optimized-N-* tiers, and ENTERPRISE takes the shared-core and db-custom-* ones."
    }

    precondition {
      condition     = !(var.database_availability_type == "REGIONAL" && local.database_is_shared_core)
      error_message = "database_availability_type REGIONAL (high availability) is not available on the shared-core tier ${var.database_tier}: use a dedicated-core tier such as db-custom-1-3840."
    }

    # Cloud Run's socket path, /cloudsql/PROJECT:REGION:NAME/.s.PGSQL.5432, must fit the 108 bytes a
    # unix socket path may have (the connection name itself at most 71 characters).
    precondition {
      condition     = length(local.database_connection_name) <= 71
      error_message = "The Cloud SQL connection name ${local.database_connection_name} is ${length(local.database_connection_name)} characters; Cloud Run allows 71. Use a shorter project_id or name."
    }
  }

  depends_on = [google_project_service.enabled]
}

resource "google_sql_database" "app" {
  name     = var.database_name
  instance = google_sql_database_instance.main.name

  # Dropping a PostgreSQL database through the API fails while anything is connected to it, and
  # destroying the instance drops it anyway: leave it to the instance.
  deletion_policy = "ABANDON"
}

resource "google_sql_user" "app" {
  name     = var.database_user
  instance = google_sql_database_instance.main.name
  password = random_password.database.result

  # A PostgreSQL user that owns objects cannot be deleted through the API; destroying the instance
  # removes it anyway.
  deletion_policy = "ABANDON"
}

# The web service's account, and the jobs' account, may connect to Cloud SQL (all three workloads use the
# database). Cloud SQL instances have no IAM policy of their own, so this is granted on the project: with
# a project used for this application alone, that is this one instance. (An IAM condition on
# resource.name would narrow it further; it is not used because Cloud Run's connection check is not
# documented to evaluate against that name.)
resource "google_project_iam_member" "runtime_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = google_service_account.runtime.member
}

resource "google_project_iam_member" "jobs_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = google_service_account.jobs.member
}
