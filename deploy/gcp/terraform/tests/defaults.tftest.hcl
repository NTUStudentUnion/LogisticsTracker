# The module's own defaults, with nothing overridden but what has no default (the project and the
# repository). Everything else in tests/ writes the service's size out, against a bigger database tier;
# this file is what proves that a plan with only the required settings works, and what it works out to:
# the db-f1-micro tier (25 connections), 1 worker x 2 threads, at most 3 instances, PostgreSQL 18.
#
#   docker run --rm -v "$PWD:/w" -w /w "$(sh ../../../.github/ci-tools/image.sh terraform)" test
#
# (after `terraform init -backend=false`).

mock_provider "google" {
  mock_data "google_project" {
    defaults = {
      number = "123456789012"
    }
  }
}

mock_provider "random" {}
mock_provider "time" {}

variables {
  project_id           = "demo-project"
  github_repository    = "example-org/example-repo"
  github_repository_id = "123456789"
  smtp_host            = "email-smtp.ap-southeast-1.amazonaws.com"
}

run "the_defaults_plan_on_the_smallest_database" {
  command = plan

  # The default tier is shared-core, and every plan says so (a failed check counts as a failure here).
  expect_failures = [check.database_tier_is_not_shared_core]

  assert {
    condition     = var.database_tier == "db-f1-micro" && local.database_version == "POSTGRES_18"
    error_message = "The default database is a db-f1-micro running PostgreSQL 18."
  }

  assert {
    condition     = google_sql_database_instance.main.settings[0].tier == "db-f1-micro" && google_sql_database_instance.main.database_version == "POSTGRES_18" && google_sql_database_instance.main.settings[0].edition == "ENTERPRISE"
    error_message = "The instance should be an Enterprise-edition db-f1-micro on PostgreSQL 18."
  }

  assert {
    condition     = local.database_max_connections == 25 && local.request_concurrency == 2 && local.connections_needed == 24
    error_message = "Defaults: 1 worker x 2 threads = 2 concurrent requests; 2 revisions (a release runs two) x 3 instances x 2 + 2 + 10 = 24 connections of the 25 a db-f1-micro allows."
  }

  assert {
    condition     = local.web_env.WEB_CONCURRENCY == "1" && local.web_env.GUNICORN_THREADS == "2" && google_cloud_run_v2_service.app.template[0].max_instance_request_concurrency == 2
    error_message = "gunicorn and Cloud Run must agree: 1 worker x 2 threads, and Cloud Run sends an instance 2 requests at once."
  }

  assert {
    condition     = google_cloud_run_v2_service.app.template[0].scaling[0].max_instance_count == 3
    error_message = "The default is 3 instances for each revision."
  }

  assert {
    condition     = var.database_pool_size == 0 && local.connections_per_worker == 2 && !contains(keys(local.web_env), "DB_POOL_MAX_SIZE")
    error_message = "The default is no pool: a connection for each thread, and no DB_POOL_MAX_SIZE in the environment."
  }
}

# The Telegram bot is optional: with only the required settings it is off, nothing of it is configured, and the
# secrets it will use are empty containers with a placeholder each, so that an application that has never
# heard of it plans, and its revision starts, exactly as before.
run "the_telegram_bot_is_off_with_only_the_required_settings" {
  command = plan

  expect_failures = [check.database_tier_is_not_shared_core]

  assert {
    condition = (
      var.telegram_enabled == false
      && local.web_env.TELEGRAM_ENABLED == "false"
      && local.web_env.TELEGRAM_RATE_LIMIT_PER_MINUTE == "30"
      && !contains(keys(local.web_env), "TELEGRAM_BOT_USERNAME")
      && !contains(keys(local.web_env), "TELEGRAM_OIDC_CLIENT_ID")
    )
    error_message = "By default the bot is off and unconfigured: TELEGRAM_ENABLED=false, 30 updates a minute, and no username or client ID."
  }

  assert {
    condition     = var.telegram_secret_placeholder && length(google_secret_manager_secret_version.telegram_placeholder) == 6
    error_message = "By default each of the six Telegram secrets has its placeholder version, so a revision can start."
  }

  # The webhook (a second way to host the bot) is off too, and while it is off the web service is given none of
  # the three secrets it would need: the plan is what it was before the option existed.
  assert {
    condition = (
      var.telegram_webhook_enabled == false
      && !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_WEBHOOK_SECRET")
      && !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_WEBHOOK_SECRET_PREVIOUS")
      && !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_BOT_TOKEN")
    )
    error_message = "By default the webhook is off and the web service holds neither a webhook secret nor the Telegram bot token."
  }
}

# The settings that are fixed in settings.tf reach the resources as written there, so a change to one of
# them is a change a reviewer sees here too (edit the local, edit this).
run "the_fixed_settings_reach_the_resources" {
  command = plan

  expect_failures = [check.database_tier_is_not_shared_core]

  assert {
    condition = (
      [for p in google_artifact_registry_repository.images.cleanup_policies : p.most_recent_versions[0].keep_count if p.id == "keep-recent"][0] == 5
      && [for p in google_artifact_registry_repository.images.cleanup_policies : p.condition[0].older_than if p.id == "delete-untagged"][0] == "604800s"
      && [for p in google_artifact_registry_repository.images.cleanup_policies : p.condition[0].older_than if p.id == "delete-old"][0] == "7776000s"
      && !google_artifact_registry_repository.images.cleanup_policy_dry_run
    )
    error_message = "Artifact Registry keeps the newest 5 versions, deletes untagged ones after 7 days and anything after 90, and does not only log."
  }

  assert {
    condition = (
      google_sql_database_instance.main.settings[0].availability_type == "ZONAL"
      && google_sql_database_instance.main.settings[0].disk_size == 10
      && google_sql_database_instance.main.settings[0].disk_autoresize_limit == 50
      && google_sql_database_instance.main.settings[0].ip_configuration[0].ssl_mode == "ENCRYPTED_ONLY"
      && google_sql_database_instance.main.settings[0].connector_enforcement == "NOT_REQUIRED"
    )
    error_message = "A zonal instance, a 10 GB disk that may grow to 50 GB, TLS only."
  }

  assert {
    condition = (
      google_sql_database_instance.main.settings[0].backup_configuration[0].start_time == "18:00"
      && google_sql_database_instance.main.settings[0].backup_configuration[0].backup_retention_settings[0].retained_backups == 14
      && google_sql_database_instance.main.settings[0].backup_configuration[0].transaction_log_retention_days == 7
      && google_sql_database_instance.main.settings[0].final_backup_config[0].retention_days == 30
      && google_sql_database_instance.main.settings[0].maintenance_window[0].day == 7
      && google_sql_database_instance.main.settings[0].maintenance_window[0].hour == 19
      && google_sql_database_instance.main.settings[0].maintenance_window[0].update_track == "stable"
    )
    error_message = "Daily backups from 18:00 UTC (14 kept), 7 days of point-in-time recovery, a final backup kept 30 days, maintenance on Sunday at 19:00 UTC on the stable track."
  }

  assert {
    condition     = google_sql_database.app.name == "logistics" && google_sql_user.app.name == "logistics_app" && local.web_env.DB_NAME == "logistics" && local.web_env.DB_USER == "logistics_app"
    error_message = "The application's database and user are logistics and logistics_app, in Cloud SQL and in the environment alike."
  }

  assert {
    condition     = google_storage_bucket.photos.location == "asia-southeast1" && [for r in google_storage_bucket.photos.lifecycle_rule : [for c in r.condition : c.days_since_noncurrent_time][0]][0] == 30
    error_message = "The photo bucket is in the service's region and erases noncurrent versions after 30 days."
  }

  assert {
    condition = (
      google_cloud_run_v2_service.app.template[0].timeout == "300s"
      && google_cloud_run_v2_service.app.template[0].execution_environment == "EXECUTION_ENVIRONMENT_GEN2"
      && google_cloud_run_v2_service.app.template[0].containers[0].resources[0].limits["cpu"] == "1"
      && google_cloud_run_v2_service.app.template[0].containers[0].resources[0].cpu_idle
      && google_cloud_run_v2_service.app.template[0].containers[0].resources[0].startup_cpu_boost
    )
    error_message = "The service: 300 s requests, second generation, one vCPU billed per request, with the start-up boost."
  }

  assert {
    condition = (
      google_cloud_run_v2_job.migrate.template[0].template[0].timeout == "900s"
      && google_cloud_run_v2_job.worker.template[0].template[0].timeout == "300s"
      && google_cloud_run_v2_job.worker.template[0].template[0].containers[0].resources[0].limits["memory"] == "512Mi"
      && google_cloud_run_v2_job.worker.template[0].template[0].containers[0].resources[0].limits["cpu"] == "1"
      && google_cloud_scheduler_job.worker.region == "asia-southeast1"
    )
    error_message = "The jobs: 15 and 5 minutes, one vCPU and 512 MiB; the scheduler job in the service's region."
  }

  assert {
    condition     = local.web_env.SMTP_PORT == "587" && local.web_env.EMAIL_FROM_NAME == "NTUSU Logistics Tracker"
    error_message = "Mail goes out on port 587, from the product's name."
  }

  assert {
    condition = (
      google_iam_workload_identity_pool.github.workload_identity_pool_id == "github"
      && google_iam_workload_identity_pool_provider.github.workload_identity_pool_provider_id == "github-actions"
      && strcontains(local.github_attribute_condition, "refs/heads/main")
      && local.github_repository_variables["GCP_CANDIDATE_TAG"] == "candidate"
      && contains(local.allowed_hosts, "candidate---logistics-tracker-123456789012.asia-southeast1.run.app")
    )
    error_message = "Only the main branch deploys, through the pool github and the provider github-actions; the smoke test's candidate address is allowed."
  }

  assert {
    condition     = local.labels == { app = "logistics-tracker", managed-by = "terraform" }
    error_message = "Every resource is labelled app and managed-by, and nothing else."
  }
}

# What the pool is for, on the smallest tier: the same 3 instances and the same 24 of 25 connections, with
# four times the threads (8 an instance instead of 2): 2 revisions x 3 instances x (1 worker x a pool of 2)
# + 2 + 10 = 24. Without the pool 8 threads would need 2 x 3 x 8 + 12 = 60.
run "a_pool_lets_the_smallest_tier_run_four_times_the_threads" {
  command = plan

  variables {
    gunicorn_threads   = 8
    database_pool_size = 2
  }

  expect_failures = [check.database_tier_is_not_shared_core]

  assert {
    condition     = local.database_max_connections == 25 && local.request_concurrency == 8 && local.connections_needed == 24
    error_message = "1 worker x 8 threads, with a pool of 2: 2 revisions x 3 instances x 2 + 2 + 10 = 24 connections of the 25 a db-f1-micro allows."
  }

  assert {
    condition     = local.web_env.DB_POOL_MAX_SIZE == "2" && google_cloud_run_v2_service.app.template[0].max_instance_request_concurrency == 8
    error_message = "The service is given the pool, and Cloud Run sends an instance 8 requests at once."
  }
}

run "eight_threads_without_a_pool_do_not_fit_the_smallest_tier" {
  command = plan

  variables {
    gunicorn_threads = 8
  }

  expect_failures = [google_cloud_run_v2_service.app, check.database_tier_is_not_shared_core]
}

# One more instance than the default would need 2 x 4 x 2 + 12 = 28 of the 25 connections.
run "one_more_instance_than_the_default_is_refused" {
  command = plan

  variables {
    max_instances = 4
  }

  expect_failures = [google_cloud_run_v2_service.app, check.database_tier_is_not_shared_core]
}
