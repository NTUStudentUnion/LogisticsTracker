# Cloud Run: the web service, and the two jobs. All three run the ONE application image (the web
# service its default command, the jobs a different one) with the same plain environment. The web
# service runs as one service account and the two jobs as another, and each is given only the secrets it
# uses (secrets.tf says which, and why).
#
# Who owns what, because two tools write to these resources:
#
#   Terraform owns everything about how they run: the size, scaling, environment, secrets, the Cloud SQL
#   connection, probes and commands.
#   The deploy pipeline owns which IMAGE runs, and which revision takes traffic. `ignore_changes` below
#   keeps a later `terraform apply` from putting the placeholder image back or undoing a rollback; see
#   the comment on each lifecycle block. The pipeline must therefore change nothing else (no
#   --set-env-vars, no --memory): whatever it changed Terraform would revert on the next apply.
#
# A consequence worth knowing: because the pipeline pins traffic to a named revision, a `terraform apply`
# that changes a setting here creates a revision that takes NO traffic until the pipeline next runs
# (run the Deploy workflow by hand to roll it out). Nothing a Terraform change does can reach users
# before the pipeline's migrate job and smoke test have passed it.

locals {
  # Environment variables of the web service and both jobs that are plain values. A blank value is left
  # out, so the application's own default applies. Secrets are below.
  plain_env = {
    for name, value in {
      DEBUG                = "false"
      PUBLIC_BASE_URL      = local.public_base_url
      ALLOWED_HOSTS        = join(",", local.allowed_hosts)
      CSRF_TRUSTED_ORIGINS = local.public_base_url
      SECURE_COOKIES       = "true"
      ENABLE_ADMIN         = tostring(var.enable_django_admin)
      INITIAL_ADMIN_EMAIL  = var.initial_admin_email

      MS_TENANT_ID        = var.microsoft_tenant_id
      MS_EXTRA_TENANT_IDS = join(",", var.microsoft_extra_tenant_ids)
      MS_CLIENT_ID        = var.microsoft_client_id
      # Email always goes through SMTP (Amazon SES). The password is a secret, below. SMTP_USE_TLS stays at
      # the application's default, true: STARTTLS, which is what Amazon SES's port 587 speaks.
      EMAIL_TRANSPORT    = "smtp"
      EMAIL_FROM_NAME    = local.email_from_name
      EMAIL_FROM_ADDRESS = var.email_from_address
      SMTP_HOST          = var.smtp_host
      SMTP_PORT          = tostring(local.smtp_port)
      SMTP_USER          = var.smtp_username
      EMAIL_LINKS        = tostring(var.email_links)

      # The worker job's full name, so that the web service can start it when mail is queued (blank, and so
      # left out, unless worker_on_demand). Built from the names, not read from the job, because the job
      # itself gets this environment too and a job that referred to itself would be a dependency cycle;
      # the worker never uses it (run_worker turns the trigger off).
      WORKER_TRIGGER_JOB = var.worker_on_demand ? "projects/${var.project_id}/locations/${var.region}/jobs/${local.worker_job_name}" : ""

      MCP_ENABLED               = tostring(var.mcp_enabled)
      MCP_RATE_LIMIT_PER_MINUTE = tostring(var.mcp_rate_limit_per_minute)

      # The Telegram bot's plain settings, for every workload (the secrets are in secrets.tf, each given only
      # to the workloads that read it; telegram_webhook_enabled changes which, for the web service alone, so it
      # is not a plain setting). TELEGRAM_ENABLED is always passed, so that "off" is stated and not assumed.
      TELEGRAM_ENABLED               = tostring(var.telegram_enabled)
      TELEGRAM_BOT_USERNAME          = var.telegram_bot_username
      TELEGRAM_OIDC_CLIENT_ID        = var.telegram_oidc_client_id
      TELEGRAM_RATE_LIMIT_PER_MINUTE = tostring(var.telegram_rate_limit_per_minute)

      MEDIA_BACKEND  = "gcs"
      GS_BUCKET_NAME = google_storage_bucket.photos.name

      # The database is named by parts, never a URL: Cloud Run cannot splice a secret into another
      # variable, and DB_PASSWORD must stay a secret. DB_HOST is the unix socket's directory.
      DB_HOST = local.database_socket_dir
      DB_NAME = local.database_name
      DB_USER = local.database_user
    } : name => value if value != ""
  }

  # Only the web service runs gunicorn; the jobs ignore these. And only the web service may have a
  # database connection pool (DB_POOL_MAX_SIZE, left out while database_pool_size is 0, so the
  # environment is then exactly what it was before the setting existed): a job is one short process
  # with one connection, and a pool would only add threads to it.
  web_env = merge(
    local.plain_env,
    {
      WEB_CONCURRENCY  = tostring(var.gunicorn_workers)
      GUNICORN_THREADS = tostring(var.gunicorn_threads)
    },
    var.database_pool_size > 0 ? {
      DB_POOL_MAX_SIZE = tostring(var.database_pool_size)
    } : {},
  )
}

# IAM changes reach Cloud Run's checks after a short, undocumented delay. A revision created in that
# gap is refused ("Permission denied on secret"), which fails the very first apply and leaves a
# half-built service to clean up. A one-time pause after the web and jobs accounts' grants is cheaper. The
# service and both jobs depend on it (a `depends_on` cannot read a local, so each names the same list), on
# the secret versions their revisions read, and on the APIs being enabled. (The six Telegram placeholder
# versions are one resource, so the service and the worker each wait for all six, not only the ones they
# read, and whether or not telegram_webhook_enabled gives the service the webhook ones: an ordering that costs
# nothing. The secrets' grants are covered by the two accessor resources below, which are for_each over the
# same lists, the web service's following telegram_webhook_enabled.)
resource "time_sleep" "runtime_iam_propagation" {
  create_duration = "60s"

  depends_on = [
    google_project_iam_member.runtime_cloudsql_client,
    google_project_iam_member.jobs_cloudsql_client,
    google_secret_manager_secret_iam_member.runtime_accessor,
    google_secret_manager_secret_iam_member.jobs_accessor,
    google_storage_bucket_iam_member.runtime_objects,
    google_storage_bucket_iam_member.jobs_objects,
  ]
}

# --- The web service ----------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "app" {
  name     = local.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  labels   = local.labels

  # Terraform refuses to destroy it while this is true. (A service holds no data: the lock is there so
  # that a change that would REPLACE it is stopped and read, not to protect anything stored in it.)
  deletion_protection = var.deletion_protection

  template {
    service_account                  = google_service_account.runtime.email
    execution_environment            = local.execution_environment
    timeout                          = "${local.request_timeout_seconds}s"
    max_instance_request_concurrency = local.request_concurrency

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    # The Cloud SQL connection: Cloud Run mounts a unix socket at /cloudsql/PROJECT:REGION:NAME and
    # connects it to the instance through the Cloud SQL connector. The caller must hold
    # roles/cloudsql.client (the web service's and the jobs' accounts both do).
    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.main.connection_name]
      }
    }

    containers {
      name  = "app"
      image = local.placeholder_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = local.cpu
          memory = var.memory
        }
        cpu_idle          = !local.cpu_always_allocated
        startup_cpu_boost = local.startup_cpu_boost
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      dynamic "env" {
        for_each = local.web_env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.web_secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value.secret_id
              version = "latest"
            }
          }
        }
      }

      # A new instance takes no request until this passes: the health path asks the database as well,
      # so a revision that cannot reach it never gets traffic. Every 5 s, 24 tries: two minutes, well
      # inside the 10 Cloud Run allows, for Django to start (several seconds, with the CPU boost).
      # No Host header is set: the application answers this path whatever Host it is sent
      # (apps/core/middleware.py), which matters because Cloud Run does not document the one it sends.
      startup_probe {
        initial_delay_seconds = 0
        period_seconds        = 5
        timeout_seconds       = 4
        failure_threshold     = 24
        http_get {
          path = local.health_check_path
        }
      }

      # Restarts an instance that has stopped answering. Deliberately slow to act (four 10-second
      # misses 30 seconds apart: two minutes), because a healthy instance whose eight threads are all
      # busy with slow photo uploads answers late, and a restart would cut those uploads off. It asks
      # /api/live, which never touches the database, so a database outage does not make Cloud Run
      # restart every instance. It is not "/" or any other page: the application answers a Host that
      # is not in ALLOWED_HOSTS with 400 on every path but the three probe paths, and an unknown
      # probe Host would then fail a healthy instance every two minutes (apps/core/middleware.py).
      liveness_probe {
        period_seconds    = 30
        timeout_seconds   = 10
        failure_threshold = 4
        http_get {
          path = local.liveness_check_path
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      # The pipeline's image, and the bookkeeping `gcloud` writes when it deploys.
      client,
      client_version,
      template[0].containers[0].image,
      template[0].containers[0].name,
      template[0].labels,
      template[0].annotations,
      # NOT `template[0].revision`, although `gcloud run services update` writes the name of the revision it
      # creates there, so the first plan after a deploy shows Terraform clearing it. Ignoring it was tried
      # (15 Dec 2026) and broke every setting change: Terraform then sends the live revision's name with
      # the new settings, and Cloud Run refuses ("409: Revision named '...' with different configuration
      # already exists"). Cleared, Cloud Run names the new revision itself; it takes no traffic (above),
      # and the cost is one idle revision when an apply follows a deploy.
      # Traffic is the pipeline's too: it pins 100% to a named revision after the smoke test passes, and
      # a rollback (`gcloud run services update-traffic --to-revisions`) pins it to an older one. If
      # Terraform managed this it would undo a rollback at its next apply.
      traffic,
    ]

    # A revision never starts when its secrets or Cloud SQL connection are refused, and a service
    # whose size contradicts the rest of the module breaks only under load, so say so at plan time.
    precondition {
      condition     = local.database_max_connections != null
      error_message = "The database tier ${var.database_tier} is not one this module knows the max_connections of. Add its memory to the table in database.tf, or set database_flags = { max_connections = \"N\" } in settings.tf, so the connection budget can be checked."
    }

    precondition {
      condition     = local.database_max_connections == null || local.connections_needed <= local.database_max_connections
      error_message = "${local.overlapping_revisions} revisions (a release runs the old one and the new one together) x max_instances ${var.max_instances} x ${var.gunicorn_workers} gunicorn workers x ${local.connections_per_worker} connections per worker (${var.database_pool_size > 0 ? "the smaller of database_pool_size ${var.database_pool_size} and gunicorn_threads ${var.gunicorn_threads}" : "one per thread, gunicorn_threads ${var.gunicorn_threads}, because database_pool_size is 0"}) + ${local.jobs_connections} (jobs) + ${local.headroom_connections} (headroom) = ${local.connections_needed} database connections, but the tier ${var.database_tier} allows ${local.database_max_connections == null ? 0 : local.database_max_connections}. Lower max_instances, workers, threads or database_pool_size, or use a bigger database_tier."
    }

    precondition {
      condition     = local.memory_mb >= local.memory_needed_mb
      error_message = "${var.gunicorn_workers} gunicorn workers decoding a worst-case photo at once, with ${local.request_concurrency} uploads in memory, need about ${local.memory_needed_mb} MB, and memory is ${var.memory} (${local.memory_mb} MB). Raise memory or lower gunicorn_workers."
    }
  }

  depends_on = [google_project_service.enabled, time_sleep.runtime_iam_propagation, google_secret_manager_secret_version.secret_key, google_secret_manager_secret_version.database_password, google_secret_manager_secret_version.microsoft_client_certificate_placeholder, google_secret_manager_secret_version.telegram_placeholder]
}

# A private service is a legitimate choice (an organization policy that restricts sharing to your own
# domain refuses the allUsers grant below, and `false` is then the only way past it), so it is a warning and
# not a refusal. But the Deploy workflow as shipped cannot release to one, and a plan is the place to say so
# before the first run does it with a 403. The pipeline would need an identity token for each smoke test
# (smoke.sh takes one in SMOKE_HEADER) and roles/run.invoker for the deploy account. Cloud Run documents that
# the token's audience stays the service's URL even for a tagged address, and that an
# X-Serverless-Authorization header carries it; but google-github-actions/auth documents its ID tokens as
# lasting at most ten minutes while a release can run for much longer, so each smoke test would need a token
# made when it runs, and how to make one from Workload Identity Federation credentials (the deploy account
# would have to be allowed to make tokens for itself) could not be tried without a real project. None of it
# was built (README.md, "Limits to know"; deploy/gcp/README.md, section 11).
check "the_pipeline_needs_a_public_service" {
  assert {
    condition     = var.allow_public_access
    error_message = "allow_public_access is false, so only identities you grant roles/run.invoker can call the service, and the Deploy workflow as shipped cannot release to it: its smoke tests call the candidate and live addresses with no identity token, Cloud Run answers 403, the candidate fails its check and no release ever goes live (traffic never moves, so nothing breaks either). This is a warning and not a refusal because an organization policy that restricts sharing to your own domain refuses the allUsers grant, and false is the only way past it; releasing then needs a change to the pipeline (deploy/gcp/README.md, section 11)."
  }
}

# Anyone may call the service. The application authenticates people itself (Microsoft sign-in, a
# session cookie), so this is how a normal public web application is published.
resource "google_cloud_run_v2_service_iam_member" "public" {
  count = var.allow_public_access ? 1 : 0

  project  = google_cloud_run_v2_service.app.project
  location = google_cloud_run_v2_service.app.location
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# --- The jobs -----------------------------------------------------------------------------------
# `max_retries = 0`, `parallelism = 1`, `task_count = 1`: one task, run once. The migrate job is not
# retried because a migration that failed should stop the deploy and be read, not be run again; the
# worker is not retried because the next minute's pass does the same work (the code makes a pass that
# overlaps another, or is cut short, safe).

resource "google_cloud_run_v2_job" "migrate" {
  name     = local.migrate_job_name
  location = var.region
  labels   = local.labels

  deletion_protection = var.deletion_protection

  template {
    parallelism = 1
    task_count  = 1

    template {
      service_account = google_service_account.jobs.email
      max_retries     = 0
      timeout         = "${local.migrate_job_timeout_seconds}s"

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.main.connection_name]
        }
      }

      containers {
        name  = "migrate"
        image = local.placeholder_image

        # A shell, for the &&: the second command (default roles and lists, the first administrator)
        # must not run if the migrations failed.
        command = ["sh", "-c"]
        args    = ["python manage.py migrate --noinput && python manage.py seed_defaults"]

        resources {
          limits = {
            cpu    = local.jobs_cpu
            memory = local.jobs_memory
          }
        }

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }

        dynamic "env" {
          for_each = local.plain_env
          content {
            name  = env.key
            value = env.value
          }
        }

        dynamic "env" {
          for_each = local.migrate_secrets
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = env.value.secret_id
                version = "latest"
              }
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
      template[0].template[0].containers[0].image,
      template[0].template[0].containers[0].name,
      template[0].labels,
      template[0].annotations,
    ]
  }

  depends_on = [google_project_service.enabled, time_sleep.runtime_iam_propagation, google_secret_manager_secret_version.secret_key, google_secret_manager_secret_version.database_password]
}

resource "google_cloud_run_v2_job" "worker" {
  name     = local.worker_job_name
  location = var.region
  labels   = local.labels

  deletion_protection = var.deletion_protection

  template {
    parallelism = 1
    task_count  = 1

    template {
      service_account = google_service_account.jobs.email
      max_retries     = 0
      timeout         = "${local.worker_job_timeout_seconds}s"

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.main.connection_name]
        }
      }

      containers {
        name  = "worker"
        image = local.placeholder_image

        # One pass: the due scheduled jobs, then the due emails. Exits 1 when a job or the delivery
        # step failed, so a red execution means something is wrong (backend/apps/notifications/AGENTS.md, "The worker command").
        command = ["python"]
        args    = ["manage.py", "run_worker", "--once"]

        resources {
          limits = {
            cpu    = local.jobs_cpu
            memory = local.jobs_memory
          }
        }

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }

        dynamic "env" {
          for_each = local.plain_env
          content {
            name  = env.key
            value = env.value
          }
        }

        dynamic "env" {
          for_each = local.worker_secrets
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = env.value.secret_id
                version = "latest"
              }
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
      template[0].template[0].containers[0].image,
      template[0].template[0].containers[0].name,
      template[0].labels,
      template[0].annotations,
    ]
  }

  depends_on = [google_project_service.enabled, time_sleep.runtime_iam_propagation, google_secret_manager_secret_version.secret_key, google_secret_manager_secret_version.database_password, google_secret_manager_secret_version.smtp_password_placeholder, google_secret_manager_secret_version.telegram_placeholder]
}
