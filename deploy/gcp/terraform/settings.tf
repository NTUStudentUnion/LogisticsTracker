# Settings that are fixed, on purpose. Each was once an input variable that nobody set: the values here are
# the ones this deployment runs with and the ones the guides and tests assume, so they are written down
# once, here, instead of being something an operator can mistype or contradict in a variable file.
#
# To change one: edit the value below and apply (`terraform plan` first, as always). A change here is a
# change to the module, so it is reviewed and committed like any other; nothing reads it from a variable
# file. Where a value is limited by Google, the comment says by what.
#
# Not here, and still variables: what differs between deployments or between operators (the project, the
# repository, the name, the sizes you may want to turn up as the site grows: database_tier, max_instances,
# gunicorn_workers, gunicorn_threads, memory, min_instances; the address, the secrets' placeholders, the
# Microsoft and SMTP settings, monitoring, and the worker's schedule). deploy/gcp/terraform/README.md lists them.

# --- Artifact Registry (artifact_registry.tf) ---------------------------------------------------------
# Cleanup keeps the newest few image versions whatever their age, deletes untagged ones after a week and
# anything after 90 days. A KEEP policy always wins over a DELETE one. Each deploy pushes one image, so
# `artifact_keep_count` is how many recent deploys can be rolled back to; a revision whose image has been
# deleted may be unable to start a new instance, so `artifact_max_age_days` stays well above how far back
# anyone would roll back.
locals {
  artifact_keep_count              = 5
  artifact_untagged_retention_days = 7
  artifact_max_age_days            = 90

  # false: the policies delete. (The provider's own default is a dry run that only logs.)
  artifact_cleanup_dry_run = false
}

# --- Cloud SQL (database.tf) --------------------------------------------------------------------------
locals {
  # 18 is what the Compose stack and CI run, so what is tested is what is deployed.
  database_version = "POSTGRES_18"

  # ENTERPRISE, because PostgreSQL 16 and later default to ENTERPRISE_PLUS, which takes only the
  # db-perf-optimized-N-* tiers and costs several times more. ENTERPRISE takes the shared-core and
  # db-custom-* tiers that database_tier is checked against.
  database_edition = "ENTERPRISE"

  # ZONAL: one zone, restarted on maintenance. REGIONAL (a standby, automatic failover, about twice the
  # price) needs a dedicated-core database_tier.
  database_availability_type = "ZONAL"

  # The SSD grows by itself up to the limit and never shrinks; the application keeps photos in Cloud
  # Storage, so the database stays small. A limit of 0 would mean none; a full disk takes the instance
  # offline, so the limit is well above what the data needs.
  database_disk_size_gb             = 10
  database_disk_autoresize_limit_gb = 50

  # Backups. The window opens at 18:00 UTC (02:00 in Singapore); 14 daily backups are kept, and the write-ahead
  # log for point-in-time recovery for 7 days (the most the Enterprise edition allows). When the instance is
  # deleted one last backup is kept for 30 days (0 turns that off).
  database_backup_start_time           = "18:00"
  database_retained_backups            = 14
  database_pitr_retention_days         = 7
  database_final_backup_retention_days = 30

  # Maintenance may restart the instance (about a minute) in a one-hour window: day 7 (Sunday), 19:00 UTC,
  # which is Monday 03:00 in Singapore. The track decides how early updates arrive: canary, stable (two
  # weeks later) or week5.
  database_maintenance_day   = 7
  database_maintenance_hour  = 19
  database_maintenance_track = "stable"

  # Extra PostgreSQL flags, name = value as strings. A max_connections flag set here is what the connection
  # check in cloud_run.tf is made against, instead of the tier's default.
  database_flags = {}

  # ENCRYPTED_ONLY refuses any connection that is not TLS (Cloud Run's connector is encrypted anyway).
  # NOT_REQUIRED connector enforcement is as closed in practice, because the instance has no authorized
  # networks. REQUIRED is a second lock, but Google does not document that Cloud Run's built-in
  # connection works with it, so it stays off until someone has tried it (README.md, "Database").
  database_ssl_mode              = "ENCRYPTED_ONLY"
  database_connector_enforcement = "NOT_REQUIRED"

  # The database and the user the application connects as. (The password is generated, kept in Secret
  # Manager and given to the application as DB_PASSWORD.) A database name cannot hold a hyphen.
  database_name = "logistics"
  database_user = "logistics_app"
}

# --- Cloud Storage (storage.tf) -----------------------------------------------------------------------
locals {
  # The bucket lives next to the service. (A multi-region such as "ASIA" would also do.)
  photo_bucket_location = var.region

  # The bucket keeps every version of a photo file. A deleted or replaced one becomes noncurrent and is
  # erased for good this many days later: the window in which it can be brought back (README.md, "Photos").
  photo_noncurrent_retention_days = 30
}

# --- Cloud Run: the web service (cloud_run.tf) --------------------------------------------------------
locals {
  # The image the service and both jobs are created with. The deploy pipeline owns the image from then
  # on. Google's public "hello" container listens on $PORT and answers 200 on every path, so the startup
  # probe passes with it, which the application image's real /api/health could not before it exists.
  placeholder_image = "us-docker.pkg.dev/cloudrun/container/hello"

  # One vCPU is enough for the default two concurrent requests an instance (the work is mostly waiting for
  # the database and Cloud Storage). Request-based billing (cpu_always_allocated = false) is safe because
  # the application checks a connection before reusing it (CONN_HEALTH_CHECKS) and cheaper when idle;
  # the start-up CPU boost shortens a cold start at no per-request cost.
  cpu                  = "1"
  cpu_always_allocated = false
  startup_cpu_boost    = true

  # How long Cloud Run lets one request run. It must not be shorter than gunicorn's own 120-second timeout
  # (deploy/gcp/gunicorn.conf.py), so that gunicorn, not Cloud Run, ends a stuck request; the slowest
  # legitimate one is a 10 MB photo upload over a slow connection. (A test holds the two together.)
  request_timeout_seconds = 300

  # Second generation: a full Linux kernel, like the Docker images this was tested in. (The jobs always
  # run on it.)
  execution_environment = "EXECUTION_ENVIRONMENT_GEN2"

  # The probes' paths. /api/health asks the database, so a revision that cannot reach it never takes
  # traffic; /api/live does not, so a database outage cannot make Cloud Run restart every healthy
  # instance. Both are answered whatever Host the probe sends (apps/core/middleware.py), and neither is
  # /healthz: Cloud Run reserves some paths that end in z. A test holds them to the paths the application
  # answers.
  health_check_path   = "/api/health"
  liveness_check_path = "/api/live"

  # The traffic tag the pipeline gives a new revision for its smoke test, reached at
  # https://TAG---NAME-PROJECTNUMBER.REGION.run.app. That host is in ALLOWED_HOSTS, so the pipeline's
  # GCP_CANDIDATE_TAG (the `github_repository_variables` output) must be this value. The address stays
  # within the 63-character DNS label Cloud Run allows for any `name` this module accepts.
  candidate_tag = "candidate"
}

# --- What the application is given (cloud_run.tf, locals.tf) ------------------------------------------
locals {
  # Host names added to ALLOWED_HOSTS besides the public address, the run.app address and the candidate
  # tag's, which are always there. A leading dot allows the name and every subdomain.
  extra_allowed_hosts = []

  # The display name on the application's emails, and the SMTP port: 587 with STARTTLS, which the
  # application uses (SMTP_USE_TLS defaults to true) and Amazon SES accepts.
  email_from_name = "NTUSU Logistics Tracker"
  smtp_port       = 587
}

# --- Cloud Run jobs and Cloud Scheduler (cloud_run.tf, scheduler.tf) ----------------------------------
locals {
  # Neither job decodes photos, so this is Django and its imports; the second generation (all jobs
  # run on it) needs at least 512Mi.
  jobs_cpu    = "1"
  jobs_memory = "512Mi"

  # How long a job may run before Cloud Run stops it. Each migration is one database transaction, so a
  # stopped migrate job leaves the schema as it was. A worker pass is the due scheduled jobs and at most 50
  # emails, normally a few seconds; one that is cut off stops after the item in hand and the next pass
  # does the rest.
  migrate_job_timeout_seconds = 900
  worker_job_timeout_seconds  = 300

  # Where the Cloud Scheduler job lives (it need not match the Cloud Run region, but Cloud Scheduler must
  # exist there: asia-southeast1 has it).
  scheduler_region = var.region
}

# --- GitHub Actions (workload_identity.tf) ------------------------------------------------------------
locals {
  # Only workflow runs on this branch may deploy: the token's ref must be refs/heads/main. A run on any other
  # branch, a pull request or a tag is refused by Google before it gets a credential. (github_environment,
  # still a variable, is a second rule on top of this one.)
  github_branch = "main"

  # The provider's ID inside the pool. (The pool's ID, workload_identity_pool_id, is still a variable: pool
  # IDs are unique across a project, so a second deployment in the same project needs its own.)
  workload_identity_provider_id = "github-actions"
}

# --- Labels (locals.tf) -------------------------------------------------------------------------------
locals {
  # Extra labels added to every resource that takes labels, on top of app=NAME and managed-by=terraform.
  extra_labels = {}
}
