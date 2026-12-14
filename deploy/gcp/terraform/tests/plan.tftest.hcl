# Plans the module against MOCK providers: no credentials, no network, nothing is created. It proves
# what can be proved without Google: that the module plans, that the derived settings are what
# README.md says, and that each plan-time safety check refuses what it exists to refuse. It cannot
# prove that Google accepts any of it (that needs a real project and `terraform apply`).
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

# A dedicated-core tier, so that the shared-core warning (the default tier) does not make every run fail,
# and a repository ID, so that the warning about leaving it out does not either; the runs that are about
# those two say so. The service's size is written out as 2 workers x 4 threads x 2 instances, which is what
# the image itself defaults to and what a 3.75 GB tier carries: the module's own defaults (1 x 2 x 3, sized
# for the db-f1-micro default) are checked in defaults.tftest.hcl, and the budget arithmetic below is
# easier to read against a tier with room.
variables {
  project_id           = "demo-project"
  github_repository    = "example-org/example-repo"
  github_repository_id = "123456789"
  database_tier        = "db-custom-1-3840"
  gunicorn_workers     = 2
  gunicorn_threads     = 4
  max_instances        = 2
}

run "defaults_plan" {
  command = plan

  assert {
    condition     = local.public_base_url == "https://logistics-tracker-123456789012.asia-southeast1.run.app"
    error_message = "PUBLIC_BASE_URL should default to the predictable run.app address."
  }

  assert {
    condition = toset(local.allowed_hosts) == toset([
      "logistics-tracker-123456789012.asia-southeast1.run.app",
      "candidate---logistics-tracker-123456789012.asia-southeast1.run.app",
    ])
    error_message = "ALLOWED_HOSTS should be the run.app address and the candidate tag's address, each once."
  }

  assert {
    condition     = local.request_concurrency == 8 && local.connections_needed == 44 && local.database_max_connections == 100
    error_message = "Defaults: 2 workers x 4 threads = 8 concurrent requests; 2 revisions (a release runs two) x 2 instances x 8 + 2 + 10 = 44 connections of the 100 a 3.75 GB tier allows."
  }

  assert {
    condition     = google_cloud_run_v2_service.app.template[0].max_instance_request_concurrency == 8
    error_message = "Cloud Run must be told to send an instance exactly as many requests as gunicorn has threads."
  }

  assert {
    condition     = local.web_env.DEBUG == "false" && local.web_env.SECURE_COOKIES == "true" && local.web_env.ENABLE_ADMIN == "false" && local.web_env.MEDIA_BACKEND == "gcs" && local.web_env.EMAIL_TRANSPORT == "graph"
    error_message = "Production settings must be on by default."
  }

  assert {
    condition     = local.web_env.DB_HOST == "/cloudsql/demo-project:asia-southeast1:logistics-tracker-db"
    error_message = "DB_HOST should be the Cloud SQL socket directory."
  }

  assert {
    condition     = !contains(keys(local.web_env), "DATABASE_URL") && !contains(keys(local.web_env), "DB_PASSWORD") && !contains(keys(local.web_env), "PORT")
    error_message = "The password must only ever be a secret reference, DATABASE_URL must not be set beside DB_*, and PORT is Cloud Run's."
  }

  assert {
    condition     = !contains(keys(local.web_env), "MS_TENANT_ID") && !contains(keys(local.web_env), "INITIAL_ADMIN_EMAIL")
    error_message = "A blank setting should be left out so the application's own default applies."
  }

  assert {
    condition     = !contains(keys(local.plain_env), "WEB_CONCURRENCY") && local.web_env.WEB_CONCURRENCY == "2" && local.web_env.GUNICORN_THREADS == "4"
    error_message = "Only the web service gets the gunicorn settings."
  }

  assert {
    condition     = google_sql_database_instance.main.deletion_protection && google_sql_database_instance.main.settings[0].deletion_protection_enabled
    error_message = "Both deletion locks must be on by default."
  }

  assert {
    condition     = google_sql_database_instance.main.settings[0].edition == "ENTERPRISE" && google_sql_database_instance.main.settings[0].ip_configuration[0].ipv4_enabled && length(google_sql_database_instance.main.settings[0].ip_configuration[0].authorized_networks) == 0
    error_message = "Enterprise edition, a public address, and no authorized networks."
  }

  assert {
    condition     = google_storage_bucket.photos.public_access_prevention == "enforced" && google_storage_bucket.photos.uniform_bucket_level_access && !google_storage_bucket.photos.force_destroy
    error_message = "The photo bucket must be private in every way."
  }

  assert {
    condition     = local.github_attribute_condition == "assertion.repository == \"example-org/example-repo\" && assertion.repository_id == \"123456789\" && assertion.ref == \"refs/heads/main\" && assertion.environment == \"production\""
    error_message = "The attribute condition should require the repository, its numeric ID, the main branch and the production environment."
  }

  assert {
    condition = (
      google_iam_workload_identity_pool_provider.github.attribute_mapping["attribute.repository"] == "assertion.repository"
      && google_iam_workload_identity_pool_provider.github.attribute_mapping["attribute.repository_id"] == "assertion.repository_id"
      && google_iam_workload_identity_pool_provider.github.attribute_mapping["attribute.ref"] == "assertion.ref"
      && google_iam_workload_identity_pool_provider.github.attribute_mapping["attribute.environment"] == "assertion.environment"
    )
    error_message = "Each claim the condition uses (repository, repository ID, ref, environment) should be mapped."
  }

  assert {
    condition     = google_cloud_run_v2_service.app.template[0].timeout == "300s" && google_cloud_run_v2_job.worker.template[0].template[0].max_retries == 0
    error_message = "Request timeout 300 s; the worker job is not retried."
  }

  # The startup probe asks the database (a revision that cannot reach it must not take traffic); the
  # liveness probe must not (a database outage must not restart every healthy instance), and both paths
  # are answered whatever Host Cloud Run sends (apps/core/middleware.py), so neither sets one.
  assert {
    condition = (
      google_cloud_run_v2_service.app.template[0].containers[0].startup_probe[0].http_get[0].path == "/api/health"
      && google_cloud_run_v2_service.app.template[0].containers[0].liveness_probe[0].http_get[0].path == "/api/live"
      && length(google_cloud_run_v2_service.app.template[0].containers[0].startup_probe[0].http_get[0].http_headers) == 0
      && length(google_cloud_run_v2_service.app.template[0].containers[0].liveness_probe[0].http_get[0].http_headers) == 0
    )
    error_message = "The startup probe should ask /api/health, the liveness probe /api/live, and neither should set a Host header."
  }
}

run "a_shared_core_tier_says_so" {
  command = plan

  variables {
    database_tier = "db-g1-small"
  }

  # A shared-core tier is the cheap one, and a plan says it is not for a site people depend on.
  expect_failures = [check.database_tier_is_not_shared_core]

  assert {
    condition     = local.database_max_connections == 50 && local.connections_needed == 44
    error_message = "A db-g1-small allows 50 connections, and 2 instances of 2 x 4 (2 revisions x 2 x 8 + 12) need 44."
  }
}

run "a_db_f1_micro_carries_no_instance_of_two_workers_by_four_threads" {
  command = plan

  variables {
    database_tier = "db-f1-micro"
    max_instances = 1 # 2 x 1 x 8 + 12 = 28, and the tier allows 25
  }

  expect_failures = [google_cloud_run_v2_service.app, check.database_tier_is_not_shared_core]
}

run "custom_domain_is_the_public_address" {
  command = plan

  variables {
    custom_domain = "logistics.example.edu.sg"
  }

  assert {
    condition     = local.public_base_url == "https://logistics.example.edu.sg" && local.web_env.CSRF_TRUSTED_ORIGINS == "https://logistics.example.edu.sg"
    error_message = "A custom domain becomes PUBLIC_BASE_URL and the trusted origin."
  }

  assert {
    condition     = contains(local.allowed_hosts, "logistics.example.edu.sg") && contains(local.allowed_hosts, "logistics-tracker-123456789012.asia-southeast1.run.app")
    error_message = "ALLOWED_HOSTS keeps the run.app address beside a custom domain."
  }

  assert {
    condition     = length(google_cloud_run_domain_mapping.app) == 0
    error_message = "No domain mapping unless create_domain_mapping is set."
  }
}

run "the_instance_can_be_named_apart_from_the_service" {
  command = plan

  variables {
    name                   = "example-app"
    database_instance_name = "shared-db"
  }

  assert {
    condition     = google_sql_database_instance.main.name == "shared-db" && local.web_env.DB_HOST == "/cloudsql/demo-project:asia-southeast1:shared-db"
    error_message = "database_instance_name should name the instance and the socket the application connects to."
  }

  assert {
    condition     = google_cloud_run_v2_service.app.name == "example-app" && google_cloud_run_v2_job.migrate.name == "example-app-migrate" && google_cloud_run_v2_job.worker.name == "example-app-worker"
    error_message = "Naming the instance must leave the service and the jobs on the base name."
  }
}

run "the_worker_is_not_started_on_demand_unless_asked" {
  command = plan

  assert {
    condition     = !contains(keys(local.plain_env), "WORKER_TRIGGER_JOB") && !contains(keys(local.web_env), "WORKER_TRIGGER_JOB")
    error_message = "Without worker_on_demand the application is not told a job to start."
  }

  assert {
    condition     = length(google_cloud_run_v2_job_iam_member.runtime_runs_worker) == 0
    error_message = "Without worker_on_demand the runtime account holds no role on the worker job."
  }
}

run "worker_on_demand_lets_the_web_service_start_the_worker_job_and_nothing_else" {
  command = plan

  variables {
    worker_on_demand = true
    worker_schedule  = "*/15 * * * *"
  }

  assert {
    condition     = local.web_env.WORKER_TRIGGER_JOB == "projects/demo-project/locations/asia-southeast1/jobs/logistics-tracker-worker"
    error_message = "The service is told the worker job's full name, as the Cloud Run Admin API wants it."
  }

  assert {
    condition     = local.plain_env.WORKER_TRIGGER_JOB == local.web_env.WORKER_TRIGGER_JOB
    error_message = "The jobs get the same environment (the worker switches the trigger off in code), so there is one place that says it."
  }

  assert {
    condition     = length(google_cloud_run_v2_job_iam_member.runtime_runs_worker) == 1 && google_cloud_run_v2_job_iam_member.runtime_runs_worker[0].role == "roles/run.invoker" && google_cloud_run_v2_job_iam_member.runtime_runs_worker[0].name == "logistics-tracker-worker"
    error_message = "The runtime account may start the worker job: roles/run.invoker on that job only, which cannot override its arguments or start the migrate job."
  }

  assert {
    condition     = google_cloud_scheduler_job.worker.schedule == "*/15 * * * *"
    error_message = "The scheduled pass stays, as the safety net, on whatever slower schedule was asked for."
  }
}

run "email_goes_through_microsoft_graph_unless_asked" {
  command = plan

  assert {
    condition     = local.web_env.EMAIL_TRANSPORT == "graph"
    error_message = "email_transport should default to graph, as before."
  }

  assert {
    condition     = !contains(keys(local.web_env), "SMTP_HOST") && !contains(keys(local.web_env), "SMTP_PORT") && !contains(keys(local.web_env), "SMTP_USER")
    error_message = "With graph the SMTP settings are left out, so the application's own defaults apply."
  }

  assert {
    condition     = contains(keys(local.secrets), "SMTP_PASSWORD") && google_secret_manager_secret.smtp_password.secret_id == "logistics-tracker-smtp-password"
    error_message = "The SMTP password secret exists whichever transport is chosen, so a revision always has the same secrets."
  }
}

run "smtp_email_is_set_up_for_a_provider_such_as_amazon_ses" {
  command = plan

  variables {
    email_transport    = "smtp"
    smtp_host          = "email-smtp.ap-southeast-1.amazonaws.com"
    smtp_username      = "AKIAEXAMPLEEXAMPLE"
    email_from_address = "logistics@example.org"
  }

  assert {
    condition     = local.web_env.EMAIL_TRANSPORT == "smtp" && local.web_env.SMTP_HOST == "email-smtp.ap-southeast-1.amazonaws.com" && local.web_env.SMTP_PORT == "587" && local.web_env.SMTP_USER == "AKIAEXAMPLEEXAMPLE"
    error_message = "smtp should hand the application the host, the port 587 and the user name."
  }

  assert {
    condition     = local.web_env.EMAIL_FROM_ADDRESS == "logistics@example.org"
    error_message = "The sender address is the same variable for both transports."
  }

  assert {
    condition     = !contains(keys(local.web_env), "SMTP_PASSWORD") && contains(keys(local.secrets), "SMTP_PASSWORD")
    error_message = "The SMTP password reaches the application only as a secret reference, never as a plain value."
  }

  assert {
    condition     = length(google_secret_manager_secret_version.smtp_password_placeholder) == 1
    error_message = "A placeholder version lets the first revision start before the real password exists."
  }

  assert {
    condition     = contains(keys(google_secret_manager_secret_iam_member.runtime_accessor), "SMTP_PASSWORD")
    error_message = "The runtime account reads the SMTP password, granted on that one secret."
  }
}

run "the_smtp_placeholder_can_be_turned_off_once_the_real_password_exists" {
  command = plan

  variables {
    smtp_secret_placeholder = false
  }

  assert {
    condition     = length(google_secret_manager_secret_version.smtp_password_placeholder) == 0
    error_message = "smtp_secret_placeholder = false should remove the placeholder version."
  }
}

run "refuses_smtp_without_a_host" {
  command = plan

  variables {
    email_transport = "smtp"
  }

  expect_failures = [var.smtp_host]
}

run "refuses_a_real_smtp_password_without_a_user_name" {
  command = plan

  variables {
    email_transport         = "smtp"
    smtp_host               = "email-smtp.ap-southeast-1.amazonaws.com"
    smtp_secret_placeholder = false
  }

  expect_failures = [var.smtp_secret_placeholder]
}

run "a_real_smtp_password_with_a_user_name_plans" {
  command = plan

  variables {
    email_transport         = "smtp"
    smtp_host               = "email-smtp.ap-southeast-1.amazonaws.com"
    smtp_username           = "AKIAEXAMPLEEXAMPLE"
    smtp_secret_placeholder = false
  }

  assert {
    condition     = length(google_secret_manager_secret_version.smtp_password_placeholder) == 0 && local.web_env.SMTP_USER == "AKIAEXAMPLEEXAMPLE"
    error_message = "With the real password in and a user name set, there is no placeholder and the user name reaches the application."
  }
}

run "refuses_an_unknown_email_transport" {
  command = plan

  variables {
    email_transport = "carrier-pigeon"
  }

  expect_failures = [var.email_transport]
}

run "refuses_a_host_that_is_a_url" {
  command = plan

  variables {
    smtp_host = "smtp://mail.example.org:587"
  }

  expect_failures = [var.smtp_host]
}

run "there_is_no_monitoring_until_an_alert_address_is_given" {
  command = plan

  assert {
    condition     = length(google_monitoring_notification_channel.email) == 0 && length(google_monitoring_uptime_check_config.site) == 0 && length(google_monitoring_alert_policy.site_down) == 0 && length(google_monitoring_alert_policy.worker_failed) == 0 && length(google_monitoring_alert_policy.mail_failed) == 0
    error_message = "Monitoring must be off by default, so an undeployed project emails nobody."
  }
}

run "an_alert_address_turns_on_the_uptime_check_and_three_alerts" {
  command = plan

  variables {
    alert_email   = "operations@example.org"
    custom_domain = "logistics.example.edu.sg"
  }

  assert {
    condition     = length(google_monitoring_notification_channel.email) == 1 && google_monitoring_notification_channel.email[0].labels.email_address == "operations@example.org"
    error_message = "One email channel, to the address given."
  }

  assert {
    condition     = google_monitoring_uptime_check_config.site[0].monitored_resource[0].labels.host == "logistics.example.edu.sg" && google_monitoring_uptime_check_config.site[0].http_check[0].path == "/api/health" && google_monitoring_uptime_check_config.site[0].http_check[0].use_ssl
    error_message = "The uptime check asks the public address's /api/health over TLS."
  }

  assert {
    condition     = length(google_monitoring_alert_policy.site_down) == 1 && length(google_monitoring_alert_policy.worker_failed) == 1 && length(google_monitoring_alert_policy.mail_failed) == 1
    error_message = "Three alerts: the site, the worker and the mail."
  }

  assert {
    condition     = strcontains(google_monitoring_alert_policy.worker_failed[0].conditions[0].condition_threshold[0].filter, "job_name=\"logistics-tracker-worker\"") && strcontains(google_monitoring_alert_policy.worker_failed[0].conditions[0].condition_threshold[0].filter, "result=\"failed\"")
    error_message = "The worker alert is about failed executions of the worker job, not of the migrate job."
  }

  assert {
    condition     = strcontains(google_monitoring_alert_policy.mail_failed[0].conditions[0].condition_matched_log[0].filter, "failed for good after") && strcontains(google_monitoring_alert_policy.mail_failed[0].conditions[0].condition_matched_log[0].filter, "job_name=\"logistics-tracker-worker\"")
    error_message = "The mail alert matches the worker's 'failed for good' log line."
  }
}

run "the_uptime_check_can_ask_another_host" {
  command = plan

  variables {
    alert_email       = "operations@example.org"
    custom_domain     = "logistics.example.edu.sg"
    uptime_check_host = "logistics-tracker-123456789012.asia-southeast1.run.app"
  }

  assert {
    condition     = google_monitoring_uptime_check_config.site[0].monitored_resource[0].labels.host == "logistics-tracker-123456789012.asia-southeast1.run.app"
    error_message = "uptime_check_host overrides the public address, for the days a certificate is still being issued."
  }
}

run "refuses_an_alert_address_that_is_not_an_email" {
  command = plan

  variables {
    alert_email = "operations"
  }

  expect_failures = [var.alert_email]
}

run "refuses_an_uptime_host_that_is_a_url" {
  command = plan

  variables {
    alert_email       = "operations@example.org"
    uptime_check_host = "https://example.org/health"
  }

  expect_failures = [var.uptime_check_host]
}

run "explicit_public_base_url_wins" {
  command = plan

  variables {
    custom_domain   = "logistics.example.edu.sg"
    public_base_url = "https://lb.example.edu.sg"
  }

  assert {
    condition     = local.public_base_url == "https://lb.example.edu.sg"
    error_message = "public_base_url overrides the custom domain."
  }
}

run "domain_mapping_when_asked" {
  command = plan

  variables {
    custom_domain         = "logistics.example.edu.sg"
    create_domain_mapping = true
  }

  assert {
    condition     = length(google_cloud_run_domain_mapping.app) == 1
    error_message = "create_domain_mapping should create the mapping."
  }
}

run "the_django_admin_is_on_only_when_asked" {
  command = plan

  variables {
    enable_django_admin = true
  }

  assert {
    condition     = local.web_env.ENABLE_ADMIN == "true" && local.plain_env.ENABLE_ADMIN == "true"
    error_message = "enable_django_admin = true must switch the Django admin on for the service and the jobs; the default run above checks it is off."
  }
}

run "private_service_has_no_public_grant" {
  command = plan

  variables {
    allow_public_access = false
  }

  # A private service is allowed (an organisation policy may refuse allUsers), but the Deploy workflow as
  # shipped cannot release to one, so the plan says so.
  expect_failures = [check.the_pipeline_needs_a_public_service]

  assert {
    condition     = length(google_cloud_run_v2_service_iam_member.public) == 0
    error_message = "allow_public_access = false must not grant allUsers."
  }
}

run "a_plan_warns_while_the_repository_id_is_unset" {
  command = plan

  variables {
    github_repository_id = null
  }

  # Optional so that the bootstrap does not depend on the repository existing, but a name can be reused, so
  # the plan says so every time. Without the ID the condition names the repository only, and the
  # repository_id claim is not mapped (a token is not refused for a mapping the condition never reads).
  expect_failures = [check.workload_identity_pins_the_repository_id]

  assert {
    condition     = local.github_attribute_condition == "assertion.repository == \"example-org/example-repo\" && assertion.ref == \"refs/heads/main\" && assertion.environment == \"production\""
    error_message = "With no repository ID the condition should be the repository, the main branch and the production environment."
  }

  assert {
    condition     = !contains(keys(google_iam_workload_identity_pool_provider.github.attribute_mapping), "attribute.repository_id")
    error_message = "attribute.repository_id should be mapped only when the condition uses it."
  }
}

run "repository_id_and_branch_only" {
  command = plan

  variables {
    github_environment = null
  }

  assert {
    condition     = local.github_attribute_condition == "assertion.repository == \"example-org/example-repo\" && assertion.repository_id == \"123456789\" && assertion.ref == \"refs/heads/main\""
    error_message = "The condition should name the repository, its ID and the branch, and no environment."
  }

  # Every claim the condition uses is mapped, and a claim it does not use is not (a token without an
  # environment must not be refused for a mapping alone once the environment rule is switched off).
  assert {
    condition = (
      google_iam_workload_identity_pool_provider.github.attribute_mapping["attribute.repository_id"] == "assertion.repository_id"
      && !contains(keys(google_iam_workload_identity_pool_provider.github.attribute_mapping), "attribute.environment")
    )
    error_message = "attribute.repository_id should be mapped, attribute.environment should not."
  }
}

# --- What must be refused ----------------------------------------------------------------------------

# Cloud Run's maximum is per revision and a release runs two at once, so the budget counts both:
# 2 revisions x 6 instances x 8 + 12 = 108 connections, and the tier allows 100. One revision's worth
# (6 x 8 + 12 = 60) would have passed, which is the mistake this guards against.
run "refuses_a_budget_that_only_fits_one_revision" {
  command = plan

  variables {
    max_instances = 6
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

run "refuses_one_step_over_the_limit" {
  command = plan

  variables {
    gunicorn_workers = 1
    gunicorn_threads = 15
    max_instances    = 3 # 2 x 3 x 15 + 12 = 102, and the tier allows 100
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

run "a_bigger_database_allows_more_instances" {
  command = plan

  variables {
    max_instances = 5 # 2 x 5 x 8 + 12 = 92 of the 100 a 3.75 GB tier allows
  }

  assert {
    condition     = local.database_max_connections == 100 && local.connections_needed == 92
    error_message = "A 3.75 GB tier allows 100 connections; 2 revisions x 5 instances x 8 + 2 + 10 = 92."
  }
}

run "the_limit_itself_is_allowed" {
  command = plan

  variables {
    gunicorn_workers = 1
    gunicorn_threads = 11
    max_instances    = 4 # 2 x 4 x 11 + 12 = 100, exactly the 100 the tier allows
  }

  assert {
    condition     = local.database_max_connections == 100 && local.connections_needed == 100
    error_message = "2 revisions x 4 instances x 11 + 2 + 10 = 100 is exactly the limit, and passes."
  }
}

run "an_explicit_max_connections_flag_is_what_is_checked" {
  command = plan

  variables {
    max_instances  = 20 # 2 x 20 x 8 + 12 = 332
    database_flags = { max_connections = "400" }
  }

  assert {
    condition     = local.database_max_connections == 400 && local.connections_needed == 332
    error_message = "A max_connections flag overrides the tier's default in the budget."
  }
}

run "refuses_memory_that_cannot_hold_the_workers" {
  command = plan

  variables {
    memory = "512Mi"
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

run "refuses_enterprise_plus_on_a_custom_tier" {
  command = plan

  variables {
    database_edition = "ENTERPRISE_PLUS"
  }

  expect_failures = [google_sql_database_instance.main]
}

run "refuses_high_availability_on_a_shared_core_tier" {
  command = plan

  variables {
    database_tier              = "db-g1-small"
    database_availability_type = "REGIONAL"
  }

  expect_failures = [google_sql_database_instance.main, check.database_tier_is_not_shared_core]
}

run "refuses_a_repository_that_is_not_owner_slash_name" {
  command = plan

  variables {
    github_repository = "not-a-repository"
  }

  expect_failures = [var.github_repository]
}

run "refuses_a_provider_with_no_branch_and_no_environment" {
  command = plan

  variables {
    github_branch      = null
    github_environment = null
  }

  expect_failures = [var.github_environment]
}

run "refuses_a_domain_mapping_without_a_domain" {
  command = plan

  variables {
    create_domain_mapping = true
  }

  expect_failures = [var.create_domain_mapping]
}

run "refuses_a_public_base_url_with_a_path" {
  command = plan

  variables {
    public_base_url = "https://example.edu.sg/app"
  }

  expect_failures = [var.public_base_url]
}

run "refuses_an_instance_name_cloud_sql_would_refuse" {
  command = plan

  variables {
    database_instance_name = "Shared_DB-"
  }

  expect_failures = [var.database_instance_name]
}

# The application refuses to start under a multi-tenant alias (backend/config/settings.py), so the plan
# refuses it first, in any capitalisation. Blank (the first apply, before the app registration exists)
# and a real directory ID or domain still plan.
run "refuses_the_common_tenant_alias" {
  command = plan

  variables {
    microsoft_tenant_id = "common"
  }

  expect_failures = [var.microsoft_tenant_id]
}

run "refuses_the_organizations_tenant_alias_in_any_capitalisation" {
  command = plan

  variables {
    microsoft_tenant_id = "Organizations"
  }

  expect_failures = [var.microsoft_tenant_id]
}

run "refuses_the_consumers_tenant_alias" {
  command = plan

  variables {
    microsoft_tenant_id = "CONSUMERS"
  }

  expect_failures = [var.microsoft_tenant_id]
}

run "a_directory_id_or_domain_is_a_valid_tenant" {
  command = plan

  variables {
    microsoft_tenant_id = "00000000-0000-0000-0000-000000000000"
  }

  assert {
    condition     = local.web_env.MS_TENANT_ID == "00000000-0000-0000-0000-000000000000"
    error_message = "A directory ID should reach the application as MS_TENANT_ID."
  }
}

run "a_blank_tenant_is_allowed_before_the_app_registration_exists" {
  command = plan

  variables {
    microsoft_tenant_id = ""
  }

  assert {
    condition     = !contains(keys(local.web_env), "MS_TENANT_ID")
    error_message = "A blank tenant ID is left out of the environment (Microsoft sign-in stays off)."
  }
}

run "refuses_a_shorter_request_timeout_than_gunicorns" {
  command = plan

  variables {
    request_timeout_seconds = 60
  }

  expect_failures = [var.request_timeout_seconds]
}
