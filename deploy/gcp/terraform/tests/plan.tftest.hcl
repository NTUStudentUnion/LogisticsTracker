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

# The service accounts' addresses are computed by Google, so a plan does not know them; giving them values
# lets a run say which account runs a workload and which one holds a grant (each_workload_gets_only_the_secrets_it_uses).
override_resource {
  target          = google_service_account.runtime
  override_during = plan
  values = {
    email  = "logistics-tracker-run@demo-project.iam.gserviceaccount.com"
    member = "serviceAccount:logistics-tracker-run@demo-project.iam.gserviceaccount.com"
    name   = "projects/demo-project/serviceAccounts/logistics-tracker-run@demo-project.iam.gserviceaccount.com"
  }
}

override_resource {
  target          = google_service_account.jobs
  override_during = plan
  values = {
    email  = "logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
    member = "serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
    name   = "projects/demo-project/serviceAccounts/logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
  }
}

override_resource {
  target          = google_service_account.deployer
  override_during = plan
  values = {
    email  = "logistics-tracker-deploy@demo-project.iam.gserviceaccount.com"
    member = "serviceAccount:logistics-tracker-deploy@demo-project.iam.gserviceaccount.com"
    name   = "projects/demo-project/serviceAccounts/logistics-tracker-deploy@demo-project.iam.gserviceaccount.com"
  }
}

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
  smtp_host            = "email-smtp.ap-southeast-1.amazonaws.com"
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
    condition     = local.web_env.DEBUG == "false" && local.web_env.SECURE_COOKIES == "true" && local.web_env.ENABLE_ADMIN == "false" && local.web_env.MEDIA_BACKEND == "gcs" && local.web_env.EMAIL_TRANSPORT == "smtp"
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
    error_message = "Without worker_on_demand the web service's account holds no role on the worker job."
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
    error_message = "The web service's account may start the worker job: roles/run.invoker on that job only, which cannot override its arguments or start the migrate job."
  }

  assert {
    condition     = google_cloud_run_v2_job_iam_member.runtime_runs_worker[0].member == "serviceAccount:logistics-tracker-run@demo-project.iam.gserviceaccount.com"
    error_message = "The caller is the web service's account, not the jobs' one: it is the web service that queues the mail."
  }

  assert {
    condition     = google_cloud_scheduler_job.worker.schedule == "*/15 * * * *"
    error_message = "The scheduled pass stays, as the safety net, on whatever slower schedule was asked for."
  }
}

run "email_always_goes_through_smtp" {
  command = plan

  assert {
    condition     = local.web_env.EMAIL_TRANSPORT == "smtp" && local.plain_env.EMAIL_TRANSPORT == "smtp"
    error_message = "The deployment sends all its email through SMTP; the Microsoft Graph transport was removed."
  }

  assert {
    condition     = local.web_env.SMTP_HOST == "email-smtp.ap-southeast-1.amazonaws.com" && local.web_env.SMTP_PORT == "587" && !contains(keys(local.web_env), "SMTP_USER")
    error_message = "The host and the port reach the application; a blank user name is left out."
  }

  assert {
    condition     = contains(keys(local.secrets), "SMTP_PASSWORD") && google_secret_manager_secret.smtp_password.secret_id == "logistics-tracker-smtp-password"
    error_message = "The SMTP password is a secret reference, in a secret called NAME-smtp-password."
  }
}

run "smtp_email_is_set_up_for_a_provider_such_as_amazon_ses" {
  command = plan

  variables {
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
    condition     = contains(keys(google_secret_manager_secret_iam_member.jobs_accessor), "SMTP_PASSWORD") && !contains(keys(google_secret_manager_secret_iam_member.runtime_accessor), "SMTP_PASSWORD")
    error_message = "The jobs' account reads the SMTP password (the worker sends the mail), granted on that one secret; the web service's account does not."
  }
}

# Which workload is given which secret, and which account may read it. The first list is a workload's
# environment as Cloud Run will have it; the grants are what lets a compromised container read the secret
# through the Secret Manager API even if it were not given it as a variable.
run "each_workload_gets_only_the_secrets_it_uses" {
  command = plan

  assert {
    condition     = toset([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE", "TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS", "TELEGRAM_OIDC_CLIENT_SECRET"])
    error_message = "By default (telegram_webhook_enabled is false) the web service gets SECRET_KEY, DB_PASSWORD, the Microsoft sign-in certificate and the Telegram gateway, previous gateway and login secrets as secret references, and neither the SMTP password, the Telegram bot token nor a webhook secret: it queues mail and Telegram messages and never sends them."
  }

  assert {
    condition     = toset([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD"])
    error_message = "The migrate job gets SECRET_KEY and DB_PASSWORD only: it migrates and seeds, signs nobody in, sends nothing and answers no bot."
  }

  assert {
    condition     = toset([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD", "TELEGRAM_BOT_TOKEN"])
    error_message = "The worker job gets SECRET_KEY, DB_PASSWORD, the SMTP password and the Telegram bot token, and neither the Microsoft sign-in certificate nor the Telegram gateway, webhook and login secrets: it sends mail and Telegram messages, signs nobody in and answers no bot."
  }

  # No secret is also given as a plain value, by any workload.
  assert {
    condition     = length(setintersection(toset(keys(local.web_env)), toset(keys(local.secrets)))) == 0
    error_message = "A secret must never be a plain environment variable."
  }

  assert {
    condition     = google_cloud_run_v2_service.app.template[0].service_account == "logistics-tracker-run@demo-project.iam.gserviceaccount.com" && google_cloud_run_v2_job.migrate.template[0].template[0].service_account == "logistics-tracker-jobs@demo-project.iam.gserviceaccount.com" && google_cloud_run_v2_job.worker.template[0].template[0].service_account == "logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
    error_message = "The web service runs as NAME-run; the migrate and worker jobs run as NAME-jobs."
  }

  assert {
    condition     = toset(keys(google_secret_manager_secret_iam_member.runtime_accessor)) == toset(["SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE", "TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS", "TELEGRAM_OIDC_CLIENT_SECRET"]) && toset([for m in google_secret_manager_secret_iam_member.runtime_accessor : m.member]) == toset(["serviceAccount:logistics-tracker-run@demo-project.iam.gserviceaccount.com"])
    error_message = "By default the web service's account may read exactly its six secrets, and neither the SMTP password, the Telegram bot token nor a webhook secret."
  }

  assert {
    condition     = toset(keys(google_secret_manager_secret_iam_member.jobs_accessor)) == toset(["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD", "TELEGRAM_BOT_TOKEN"]) && toset([for m in google_secret_manager_secret_iam_member.jobs_accessor : m.member]) == toset(["serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"])
    error_message = "The jobs' account may read exactly its four secrets, and neither the Microsoft sign-in certificate nor the Telegram gateway, webhook and login secrets."
  }

  assert {
    condition     = google_project_iam_member.runtime_cloudsql_client.role == "roles/cloudsql.client" && google_project_iam_member.jobs_cloudsql_client.role == "roles/cloudsql.client" && google_project_iam_member.jobs_cloudsql_client.member == "serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
    error_message = "Both accounts connect to Cloud SQL (all three workloads use the database)."
  }

  assert {
    condition     = google_storage_bucket_iam_member.runtime_objects.role == "roles/storage.objectUser" && google_storage_bucket_iam_member.jobs_objects.role == "roles/storage.objectUser" && google_storage_bucket_iam_member.jobs_objects.bucket == google_storage_bucket_iam_member.runtime_objects.bucket
    error_message = "Both accounts reach the photo bucket: the jobs' one for one-off commands such as prune_item_images."
  }

  assert {
    condition     = google_service_account_iam_member.deployer_acts_as_runtime.member == google_service_account.deployer.member && google_service_account_iam_member.deployer_acts_as_jobs.member == google_service_account.deployer.member
    error_message = "The pipeline may act as the web service's account and the jobs' account (Cloud Run refuses a deploy otherwise)."
  }
}

run "the_smtp_placeholder_can_be_turned_off_once_the_real_password_exists" {
  command = plan

  variables {
    smtp_username           = "AKIAEXAMPLEEXAMPLE"
    smtp_secret_placeholder = false
  }

  assert {
    condition     = length(google_secret_manager_secret_version.smtp_password_placeholder) == 0
    error_message = "smtp_secret_placeholder = false should remove the placeholder version."
  }
}

run "refuses_a_blank_smtp_host" {
  command = plan

  variables {
    smtp_host = ""
  }

  expect_failures = [var.smtp_host]
}

run "refuses_a_real_smtp_password_without_a_user_name" {
  command = plan

  variables {
    smtp_secret_placeholder = false
  }

  expect_failures = [var.smtp_secret_placeholder]
}

run "a_real_smtp_password_with_a_user_name_plans" {
  command = plan

  variables {
    smtp_username           = "AKIAEXAMPLEEXAMPLE"
    smtp_secret_placeholder = false
  }

  assert {
    condition     = length(google_secret_manager_secret_version.smtp_password_placeholder) == 0 && local.web_env.SMTP_USER == "AKIAEXAMPLEEXAMPLE"
    error_message = "With the real password in and a user name set, there is no placeholder and the user name reaches the application."
  }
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

# --- The Telegram bot ---------------------------------------------------------------------------------
# Four plain settings for every workload, and six secrets that are empty containers, each given only to the
# workloads that read it (which workload gets which is also asserted, as sets, in
# each_workload_gets_only_the_secrets_it_uses above). One variable, telegram_webhook_enabled, changes what the
# WEB SERVICE alone is given: with it false (the default) the web service holds none of the webhook secrets
# nor the bot token, with it true exactly those three more. The two jobs are the same either way.

run "the_telegram_bot_is_off_by_default_in_every_workload" {
  command = plan

  assert {
    condition = (
      local.plain_env.TELEGRAM_ENABLED == "false"
      && local.web_env.TELEGRAM_ENABLED == "false"
      && local.plain_env.TELEGRAM_RATE_LIMIT_PER_MINUTE == "30"
      && !contains(keys(local.plain_env), "TELEGRAM_BOT_USERNAME")
      && !contains(keys(local.plain_env), "TELEGRAM_OIDC_CLIENT_ID")
    )
    error_message = "By default the bot is off (TELEGRAM_ENABLED is stated as false, not left to the application's default), the limit is 30 a minute, and a blank username and client ID are left out."
  }

  assert {
    condition = (
      [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value if e.name == "TELEGRAM_ENABLED"] == ["false"]
      && [for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.value if e.name == "TELEGRAM_ENABLED"] == ["false"]
      && [for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.value if e.name == "TELEGRAM_ENABLED"] == ["false"]
    )
    error_message = "The web service and both jobs carry TELEGRAM_ENABLED=false: the worker must not queue or send Telegram messages either."
  }
}

run "the_telegram_secrets_are_empty_containers_that_start_with_a_public_placeholder" {
  command = plan

  assert {
    condition = (
      google_secret_manager_secret.telegram_gateway_secret.secret_id == "logistics-tracker-telegram-gateway-secret"
      && google_secret_manager_secret.telegram_gateway_secret_previous.secret_id == "logistics-tracker-telegram-gateway-secret-previous"
      && google_secret_manager_secret.telegram_webhook_secret.secret_id == "logistics-tracker-telegram-webhook-secret"
      && google_secret_manager_secret.telegram_webhook_secret_previous.secret_id == "logistics-tracker-telegram-webhook-secret-previous"
      && google_secret_manager_secret.telegram_oidc_client_secret.secret_id == "logistics-tracker-telegram-oidc-client-secret"
      && google_secret_manager_secret.telegram_bot_token.secret_id == "logistics-tracker-telegram-bot-token"
    )
    error_message = "The six Telegram secrets are called NAME-telegram-gateway-secret, ...-gateway-secret-previous, ...-webhook-secret, ...-webhook-secret-previous, ...-oidc-client-secret and ...-bot-token."
  }

  assert {
    condition = (
      toset(keys(google_secret_manager_secret_version.telegram_placeholder)) == toset(["TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS", "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_WEBHOOK_SECRET_PREVIOUS", "TELEGRAM_OIDC_CLIENT_SECRET", "TELEGRAM_BOT_TOKEN"])
      && alltrue([for v in values(google_secret_manager_secret_version.telegram_placeholder) : nonsensitive(v.secret_data) == "placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add"])
    )
    error_message = "Each of the six gets one placeholder version, the exact public text the application reads as not set (backend/config/settings.py, _SECRET_PLACEHOLDER), so that a revision can start before the real values exist, with the webhook on or off."
  }

  # Abandoned, not deleted, when the switch is turned off: some of the six never get a real value, and a
  # secret with no version stops the service starting.
  assert {
    condition     = alltrue([for v in values(google_secret_manager_secret_version.telegram_placeholder) : v.deletion_policy == "ABANDON"])
    error_message = "The Telegram placeholders must be ABANDONED, not deleted, when telegram_secret_placeholder is turned off: the login client secret, the webhook secrets (while the bot runs on Serverless) and the previous secrets may never hold anything else."
  }

  assert {
    condition     = !contains(keys(local.plain_env), "TELEGRAM_GATEWAY_SECRET") && !contains(keys(local.plain_env), "TELEGRAM_BOT_TOKEN") && !contains(keys(local.plain_env), "TELEGRAM_OIDC_CLIENT_SECRET") && !contains(keys(local.plain_env), "TELEGRAM_GATEWAY_SECRET_PREVIOUS") && !contains(keys(local.plain_env), "TELEGRAM_WEBHOOK_SECRET") && !contains(keys(local.plain_env), "TELEGRAM_WEBHOOK_SECRET_PREVIOUS")
    error_message = "A Telegram secret is only ever a secret reference, never a plain value."
  }
}

run "the_telegram_placeholders_are_left_alone_when_the_switch_is_off" {
  command = plan

  variables {
    telegram_secret_placeholder = false
  }

  assert {
    condition     = length(google_secret_manager_secret_version.telegram_placeholder) == 0
    error_message = "telegram_secret_placeholder = false should stop Terraform managing the placeholder versions (it abandons them: it never deletes one)."
  }

  assert {
    condition     = length(google_secret_manager_secret.telegram_bot_token.secret_id) > 0 && length(local.telegram_secrets) == 6
    error_message = "The six containers stay when the switch is off."
  }
}

run "the_telegram_settings_reach_all_three_workloads" {
  command = plan

  variables {
    telegram_enabled               = true
    telegram_bot_username          = "NTUSULogisticsBot"
    telegram_oidc_client_id        = "1234567890"
    telegram_rate_limit_per_minute = 10
  }

  assert {
    condition = (
      local.plain_env.TELEGRAM_ENABLED == "true"
      && local.plain_env.TELEGRAM_BOT_USERNAME == "NTUSULogisticsBot"
      && local.plain_env.TELEGRAM_OIDC_CLIENT_ID == "1234567890"
      && local.plain_env.TELEGRAM_RATE_LIMIT_PER_MINUTE == "10"
    )
    error_message = "telegram_enabled, telegram_bot_username, telegram_oidc_client_id and telegram_rate_limit_per_minute should reach the application as TELEGRAM_ENABLED, TELEGRAM_BOT_USERNAME, TELEGRAM_OIDC_CLIENT_ID and TELEGRAM_RATE_LIMIT_PER_MINUTE."
  }

  assert {
    condition = (
      [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value if e.name == "TELEGRAM_BOT_USERNAME"] == ["NTUSULogisticsBot"]
      && [for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.value if e.name == "TELEGRAM_ENABLED"] == ["true"]
      && [for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.value if e.name == "TELEGRAM_ENABLED"] == ["true"]
      && [for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.value if e.name == "TELEGRAM_RATE_LIMIT_PER_MINUTE"] == ["10"]
    )
    error_message = "The plain Telegram settings are given to the web service and to both jobs (the worker decides whether to send, so it needs the switch)."
  }
}

# Which secret reaches which workload, by name and by the secret it points at (each_workload_gets_only_the_secrets_it_uses
# has the sets; this has the references and the grants, one secret at a time).
run "each_telegram_secret_reaches_only_the_workload_that_uses_it" {
  command = plan

  # Gateway secret, its previous value and the login client secret: the web service, which answers the bot
  # and runs "Log in with Telegram".
  assert {
    condition = (
      [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_GATEWAY_SECRET"] == ["logistics-tracker-telegram-gateway-secret"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_GATEWAY_SECRET_PREVIOUS"] == ["logistics-tracker-telegram-gateway-secret-previous"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_OIDC_CLIENT_SECRET"] == ["logistics-tracker-telegram-oidc-client-secret"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].version if e.name == "TELEGRAM_GATEWAY_SECRET"] == ["latest"]
    )
    error_message = "The web service reads the gateway secret, its previous value and the login client secret, each at the version latest."
  }

  # The bot token: the worker, which pushes the notifications.
  assert {
    condition = (
      [for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_BOT_TOKEN"] == ["logistics-tracker-telegram-bot-token"]
      && [for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.value_source[0].secret_key_ref[0].version if e.name == "TELEGRAM_BOT_TOKEN"] == ["latest"]
    )
    error_message = "The worker job reads the bot token, at the version latest."
  }

  # And nobody else, with the webhook off (the default): the token that can send messages as the bot is never
  # in the workload the internet reaches, and a job never holds the secret that proves an update came from
  # Telegram.
  assert {
    condition = (
      !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_BOT_TOKEN")
      && !contains([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name], "TELEGRAM_BOT_TOKEN")
      && !contains([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name], "TELEGRAM_GATEWAY_SECRET")
      && !contains([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name], "TELEGRAM_GATEWAY_SECRET_PREVIOUS")
      && !contains([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name], "TELEGRAM_OIDC_CLIENT_SECRET")
      && !contains([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name], "TELEGRAM_GATEWAY_SECRET")
      && !contains([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name], "TELEGRAM_OIDC_CLIENT_SECRET")
    )
    error_message = "By default the bot token reaches the worker only (not the web service or the migrate job), and the gateway and login secrets reach the web service only."
  }

  # The grants follow, secret by secret: what a compromised container could read through the API.
  assert {
    condition = (
      google_secret_manager_secret_iam_member.jobs_accessor["TELEGRAM_BOT_TOKEN"].member == "serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
      && google_secret_manager_secret_iam_member.jobs_accessor["TELEGRAM_BOT_TOKEN"].role == "roles/secretmanager.secretAccessor"
      && !contains(keys(google_secret_manager_secret_iam_member.runtime_accessor), "TELEGRAM_BOT_TOKEN")
      && google_secret_manager_secret_iam_member.runtime_accessor["TELEGRAM_GATEWAY_SECRET"].member == "serviceAccount:logistics-tracker-run@demo-project.iam.gserviceaccount.com"
      && !contains(keys(google_secret_manager_secret_iam_member.jobs_accessor), "TELEGRAM_GATEWAY_SECRET")
      && !contains(keys(google_secret_manager_secret_iam_member.jobs_accessor), "TELEGRAM_GATEWAY_SECRET_PREVIOUS")
      && !contains(keys(google_secret_manager_secret_iam_member.jobs_accessor), "TELEGRAM_OIDC_CLIENT_SECRET")
    )
    error_message = "By default only the jobs' account may read the bot token, and only the web service's account the gateway, previous gateway and login secrets."
  }
}

# --- The webhook (telegram_webhook_enabled) -------------------------------------------------------------------
# A second way to host the bot: Telegram posts to the site, and the site sends the replies, so the web service
# needs the bot token and the webhook secrets. Off by default, and then NOTHING changes for the web service.

run "with_the_webhook_off_the_web_service_holds_no_webhook_secret_and_no_bot_token" {
  command = plan

  # The default, written out: the variable is false and the bot is on, which is the Serverless set-up.
  variables {
    telegram_enabled         = true
    telegram_bot_username    = "NTUSULogisticsBot"
    telegram_webhook_enabled = false
  }

  assert {
    condition = (
      !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_WEBHOOK_SECRET")
      && !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_WEBHOOK_SECRET_PREVIOUS")
      && !contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "TELEGRAM_BOT_TOKEN")
      && !contains(keys(google_secret_manager_secret_iam_member.runtime_accessor), "TELEGRAM_WEBHOOK_SECRET")
      && !contains(keys(google_secret_manager_secret_iam_member.runtime_accessor), "TELEGRAM_WEBHOOK_SECRET_PREVIOUS")
      && !contains(keys(google_secret_manager_secret_iam_member.runtime_accessor), "TELEGRAM_BOT_TOKEN")
    )
    error_message = "With telegram_webhook_enabled false the web service is given none of TELEGRAM_WEBHOOK_SECRET, TELEGRAM_WEBHOOK_SECRET_PREVIOUS and TELEGRAM_BOT_TOKEN, and its account may read none of them, even with the bot on."
  }

  # The containers and their placeholders exist anyway, so that switching the mode on is one variable.
  assert {
    condition = (
      length(google_secret_manager_secret.telegram_webhook_secret.secret_id) > 0
      && length(google_secret_manager_secret.telegram_webhook_secret_previous.secret_id) > 0
      && contains(keys(google_secret_manager_secret_version.telegram_placeholder), "TELEGRAM_WEBHOOK_SECRET")
      && contains(keys(google_secret_manager_secret_version.telegram_placeholder), "TELEGRAM_WEBHOOK_SECRET_PREVIOUS")
    )
    error_message = "The two webhook secrets exist, each with its placeholder, whether or not the webhook is on."
  }
}

run "with_the_webhook_on_only_the_web_service_gains_the_three_secrets" {
  command = plan

  variables {
    telegram_enabled         = true
    telegram_bot_username    = "NTUSULogisticsBot"
    telegram_webhook_enabled = true
  }

  # The web service: the six it always has, plus exactly the webhook secret, its previous value and the bot token.
  assert {
    condition = toset([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset([
      "SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE",
      "TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS", "TELEGRAM_OIDC_CLIENT_SECRET",
      "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_WEBHOOK_SECRET_PREVIOUS", "TELEGRAM_BOT_TOKEN",
    ])
    error_message = "With telegram_webhook_enabled the web service gets its six secrets and exactly three more: TELEGRAM_WEBHOOK_SECRET, TELEGRAM_WEBHOOK_SECRET_PREVIOUS and TELEGRAM_BOT_TOKEN (and not the SMTP password)."
  }

  assert {
    condition = (
      [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_WEBHOOK_SECRET"] == ["logistics-tracker-telegram-webhook-secret"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_WEBHOOK_SECRET_PREVIOUS"] == ["logistics-tracker-telegram-webhook-secret-previous"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_BOT_TOKEN"] == ["logistics-tracker-telegram-bot-token"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].version if e.name == "TELEGRAM_WEBHOOK_SECRET"] == ["latest"]
      && [for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.value_source[0].secret_key_ref[0].version if e.name == "TELEGRAM_BOT_TOKEN"] == ["latest"]
    )
    error_message = "The web service reads the webhook secret, its previous value and the bot token, each at the version latest."
  }

  # The web service's account may read exactly those nine (the grants follow the environment).
  assert {
    condition = (
      toset(keys(google_secret_manager_secret_iam_member.runtime_accessor)) == toset([
        "SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE",
        "TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS", "TELEGRAM_OIDC_CLIENT_SECRET",
        "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_WEBHOOK_SECRET_PREVIOUS", "TELEGRAM_BOT_TOKEN",
      ])
      && toset([for m in google_secret_manager_secret_iam_member.runtime_accessor : m.member]) == toset(["serviceAccount:logistics-tracker-run@demo-project.iam.gserviceaccount.com"])
      && google_secret_manager_secret_iam_member.runtime_accessor["TELEGRAM_BOT_TOKEN"].role == "roles/secretmanager.secretAccessor"
    )
    error_message = "With the webhook the web service's account may read its six secrets and the webhook secret, its previous value and the bot token: nine, and nothing else."
  }

  # The jobs are unchanged: migrate holds two, the worker four (the bot token among them, as always), and
  # neither job, nor the jobs' account, ever holds a webhook secret.
  assert {
    condition = (
      toset([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD"])
      && toset([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD", "TELEGRAM_BOT_TOKEN"])
      && toset(keys(google_secret_manager_secret_iam_member.jobs_accessor)) == toset(["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD", "TELEGRAM_BOT_TOKEN"])
      && toset([for m in google_secret_manager_secret_iam_member.jobs_accessor : m.member]) == toset(["serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"])
    )
    error_message = "The webhook changes nothing for the jobs: the migrate job still holds two secrets and the worker still four, with the bot token, and the jobs' account may read the same four."
  }

  # Where the bot token is in the worker, it stays the same reference as before.
  assert {
    condition = (
      [for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.value_source[0].secret_key_ref[0].secret if e.name == "TELEGRAM_BOT_TOKEN"] == ["logistics-tracker-telegram-bot-token"]
      && google_secret_manager_secret_iam_member.jobs_accessor["TELEGRAM_BOT_TOKEN"].member == "serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"
    )
    error_message = "The worker job still reads the bot token, and the jobs' account may still read it."
  }

  # And a webhook secret is never a plain value, nor a setting of the jobs: the switch adds no plain variable.
  assert {
    condition = (
      length([for name in keys(local.web_env) : name if strcontains(name, "WEBHOOK")]) == 0
      && length([for name in keys(local.plain_env) : name if strcontains(name, "WEBHOOK")]) == 0
      && !contains(keys(local.web_env), "TELEGRAM_BOT_TOKEN")
      && local.web_env.TELEGRAM_ENABLED == "true"
    )
    error_message = "The webhook switch adds no plain environment variable: the three secrets are secret references only, and TELEGRAM_ENABLED is still what turns the bot on."
  }
}

run "the_webhook_cannot_be_turned_on_without_the_bot" {
  command = plan

  variables {
    telegram_webhook_enabled = true
  }

  expect_failures = [var.telegram_webhook_enabled]
}

run "the_telegram_addresses_are_printed_for_botfather_and_the_bot" {
  command = plan

  variables {
    custom_domain = "logistics.example.edu.sg"
  }

  assert {
    condition     = output.telegram_login_redirect_uri == "https://logistics.example.edu.sg/api/auth/telegram/callback" && output.telegram_gateway_url == "https://logistics.example.edu.sg/api/telegram/gateway"
    error_message = "The login callback and the gateway address follow the public address (PUBLIC_BASE_URL)."
  }

  assert {
    condition     = output.telegram_webhook_url == "https://logistics.example.edu.sg/api/telegram/webhook"
    error_message = "The webhook address (what `telegram_webhook set` registers) follows the public address too: PUBLIC_BASE_URL plus /api/telegram/webhook."
  }

  assert {
    condition     = output.secret_ids.telegram_webhook_secret == "logistics-tracker-telegram-webhook-secret" && output.secret_ids.telegram_webhook_secret_previous == "logistics-tracker-telegram-webhook-secret-previous" && length(output.secret_ids) == 10
    error_message = "The secret_ids output names the webhook secret and its previous value, among the ten secrets."
  }
}

run "a_bot_username_is_checked_the_way_the_application_checks_it" {
  command = plan

  variables {
    telegram_enabled      = true
    telegram_bot_username = "ntusu_logistics_bot"
  }

  assert {
    condition     = local.plain_env.TELEGRAM_BOT_USERNAME == "ntusu_logistics_bot"
    error_message = "Letters, digits and underscores, ending in bot in any capitalisation, plan."
  }
}

run "the_shortest_and_the_longest_bot_usernames_plan" {
  command = plan

  variables {
    telegram_bot_username = "abBOT" # 5 characters: the shortest username Telegram allows
  }

  assert {
    condition     = local.plain_env.TELEGRAM_BOT_USERNAME == "abBOT"
    error_message = "A 7-character username plans."
  }
}

run "thirty_two_characters_are_the_longest_bot_username" {
  command = plan

  variables {
    telegram_bot_username = "abcdefghijklmnopqrstuvwxyzabcbot" # 32 characters
  }

  assert {
    condition     = length(local.plain_env.TELEGRAM_BOT_USERNAME) == 32
    error_message = "A 32-character username plans."
  }
}

run "refuses_a_bot_username_with_an_at_sign" {
  command = plan

  variables {
    telegram_bot_username = "@NTUSULogisticsBot"
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_a_bot_username_that_does_not_end_in_bot" {
  command = plan

  variables {
    telegram_bot_username = "NTUSULogistics"
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_a_bot_username_with_a_hyphen" {
  command = plan

  variables {
    telegram_bot_username = "ntusu-logistics-bot"
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_a_bot_username_that_starts_with_a_digit" {
  command = plan

  variables {
    telegram_bot_username = "1ntusulogisticsbot"
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_a_bot_username_of_thirty_three_characters" {
  command = plan

  variables {
    telegram_bot_username = "abcdefghijklmnopqrstuvwxyzabcdbot" # 33 characters
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_a_bot_username_shorter_than_the_application_accepts" {
  command = plan

  variables {
    telegram_bot_username = "abot" # 4 characters: Telegram usernames start at 5
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_a_bot_username_with_a_space" {
  command = plan

  variables {
    telegram_bot_username = "NTUSU Logistics Bot"
  }

  expect_failures = [var.telegram_bot_username]
}

run "refuses_turning_the_bot_on_without_a_username" {
  command = plan

  variables {
    telegram_enabled = true
  }

  expect_failures = [var.telegram_enabled]
}

run "a_username_without_turning_the_bot_on_plans" {
  command = plan

  variables {
    telegram_bot_username = "NTUSULogisticsBot"
  }

  assert {
    condition     = local.plain_env.TELEGRAM_ENABLED == "false" && local.plain_env.TELEGRAM_BOT_USERNAME == "NTUSULogisticsBot"
    error_message = "The username alone leaves the bot off."
  }
}

run "refuses_a_login_client_id_that_is_not_a_number" {
  command = plan

  variables {
    telegram_oidc_client_id = "12ab"
  }

  expect_failures = [var.telegram_oidc_client_id]
}

run "refuses_a_login_client_id_with_a_space" {
  command = plan

  variables {
    telegram_oidc_client_id = "1234 5678"
  }

  expect_failures = [var.telegram_oidc_client_id]
}

run "refuses_a_negative_telegram_rate_limit" {
  command = plan

  variables {
    telegram_rate_limit_per_minute = -1
  }

  expect_failures = [var.telegram_rate_limit_per_minute]
}

run "refuses_a_fractional_telegram_rate_limit" {
  command = plan

  variables {
    telegram_rate_limit_per_minute = 1.5
  }

  expect_failures = [var.telegram_rate_limit_per_minute]
}

run "a_telegram_rate_limit_of_zero_turns_the_limit_off_and_still_reaches_the_application" {
  command = plan

  variables {
    telegram_rate_limit_per_minute = 0
  }

  assert {
    condition     = local.plain_env.TELEGRAM_RATE_LIMIT_PER_MINUTE == "0"
    error_message = "0 is a value (no limit), not a blank to be dropped: it must reach the application as TELEGRAM_RATE_LIMIT_PER_MINUTE=0."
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

# --- The database connection pool (database_pool_size) ---------------------------------------------------
# With a pool the budget counts min(pool, threads) connections for each worker instead of one per thread.
# Off (0, the default), nothing about the numbers above or the environment changes: the defaults_plan run
# asserts it and every run above still holds.

run "no_pool_is_the_default_and_the_environment_has_no_trace_of_one" {
  command = plan

  assert {
    condition     = var.database_pool_size == 0 && local.connections_per_worker == 4 && !contains(keys(local.web_env), "DB_POOL_MAX_SIZE") && !contains(keys(local.plain_env), "DB_POOL_MAX_SIZE")
    error_message = "With database_pool_size 0 a worker holds one connection per thread (4), and no DB_POOL_MAX_SIZE is set anywhere."
  }
}

# 2 workers x 16 threads (32 requests at once, which memory carries: 2 x 425 + 32 x 10 = 1170 MB) on a
# tier of 100 connections, with a pool of 11 for each worker: 2 revisions x 2 instances x 2 workers x 11
# + 2 + 10 = 100, exactly the limit. Without the pool the same service would need 2 x 2 x 2 x 16 + 12 = 140.
run "a_pool_is_counted_by_its_size_and_the_limit_itself_is_allowed" {
  command = plan

  variables {
    gunicorn_workers   = 2
    gunicorn_threads   = 16
    max_instances      = 2
    database_pool_size = 11
  }

  assert {
    condition     = local.request_concurrency == 32 && local.connections_per_worker == 11 && local.connections_needed == 100 && local.database_max_connections == 100
    error_message = "2 revisions x 2 instances x 2 workers x a pool of 11 + 2 + 10 = 100 connections of the 100 a 3.75 GB tier allows, for 32 concurrent requests an instance."
  }

  assert {
    condition     = google_cloud_run_v2_service.app.template[0].max_instance_request_concurrency == 32
    error_message = "Cloud Run still sends an instance one request for each thread: the pool does not change the concurrency."
  }

  assert {
    condition     = local.web_env.DB_POOL_MAX_SIZE == "11" && local.web_env.GUNICORN_THREADS == "16"
    error_message = "The web service is given the pool's size next to its threads."
  }

  assert {
    condition = (
      !contains(keys(local.plain_env), "DB_POOL_MAX_SIZE")
      && !contains([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name], "DB_POOL_MAX_SIZE")
      && !contains([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name], "DB_POOL_MAX_SIZE")
      && contains([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name], "DB_POOL_MAX_SIZE")
    )
    error_message = "Only the web service gets a pool: a job is one short process with one connection."
  }
}

run "refuses_a_pool_one_connection_too_large" {
  command = plan

  variables {
    gunicorn_workers   = 2
    gunicorn_threads   = 16
    max_instances      = 2
    database_pool_size = 12 # 2 x 2 x 2 x 12 + 12 = 108, and the tier allows 100
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

# The same service with no pool is what the pool was for: 2 x 2 x 2 x 16 + 12 = 140 connections.
run "the_same_threads_without_a_pool_are_refused" {
  command = plan

  variables {
    gunicorn_workers = 2
    gunicorn_threads = 16
    max_instances    = 2
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

# A thread borrows one connection at a time, so a pool larger than the threads is never full: it counts
# as the threads, and a setting that was meant as "plenty" is not charged for.
run "a_pool_larger_than_the_threads_counts_the_threads" {
  command = plan

  variables {
    database_pool_size = 20 # gunicorn_threads is 4
  }

  assert {
    condition     = local.connections_per_worker == 4 && local.connections_needed == 44
    error_message = "A pool of 20 over 4 threads holds at most 4 connections a worker: 2 x 2 x 2 x 4 + 12 = 44."
  }
}

run "a_pool_equal_to_the_threads_changes_no_connection_count" {
  command = plan

  variables {
    database_pool_size = 4
  }

  assert {
    condition     = local.connections_per_worker == 4 && local.connections_needed == 44
    error_message = "A pool as large as the threads costs what the threads cost (44), so turning it on is budget-neutral."
  }
}

run "refuses_a_pool_size_that_is_not_a_whole_number_in_range" {
  command = plan

  variables {
    database_pool_size = 65
  }

  expect_failures = [var.database_pool_size]
}

run "refuses_memory_that_cannot_hold_the_workers" {
  command = plan

  variables {
    memory = "512Mi"
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

# The edition is fixed at ENTERPRISE (settings.tf), which cannot run a tier made for ENTERPRISE_PLUS. (The
# service is not planned after that: it connects to the instance.)
run "refuses_a_tier_that_needs_enterprise_plus" {
  command = plan

  variables {
    database_tier = "db-perf-optimized-N-8"
  }

  expect_failures = [google_sql_database_instance.main]
}

# A tier the module has no memory figure for cannot have its connection budget checked.
run "refuses_a_tier_whose_max_connections_it_cannot_tell" {
  command = plan

  variables {
    database_tier = "db-n1-standard-1"
  }

  expect_failures = [google_cloud_run_v2_service.app]
}

run "refuses_a_repository_that_is_not_owner_slash_name" {
  command = plan

  variables {
    github_repository = "not-a-repository"
  }

  expect_failures = [var.github_repository]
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

run "extra_tenants_reach_the_application_as_one_list" {
  command = plan

  variables {
    microsoft_tenant_id        = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    microsoft_extra_tenant_ids = ["9f8e7d6c-5b4a-4392-8180-7f6e5d4c3b2a", "11111111-2222-3333-4444-555555555555"]
  }

  assert {
    condition     = local.web_env.MS_EXTRA_TENANT_IDS == "9f8e7d6c-5b4a-4392-8180-7f6e5d4c3b2a,11111111-2222-3333-4444-555555555555"
    error_message = "The extra tenants should reach the application as MS_EXTRA_TENANT_IDS, comma-separated."
  }
}

run "no_extra_tenants_leaves_the_variable_out" {
  command = plan

  variables {
    microsoft_tenant_id = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
  }

  assert {
    condition     = !contains(keys(local.web_env), "MS_EXTRA_TENANT_IDS")
    error_message = "With no extra tenants MS_EXTRA_TENANT_IDS is left out of the environment."
  }
}

run "refuses_an_alias_or_a_domain_as_an_extra_tenant" {
  command = plan

  variables {
    microsoft_tenant_id        = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    microsoft_extra_tenant_ids = ["organizations", "e.ntu.edu.sg"]
  }

  expect_failures = [var.microsoft_extra_tenant_ids]
}

run "refuses_extra_tenants_next_to_a_home_tenant_that_is_not_an_id" {
  command = plan

  variables {
    microsoft_tenant_id        = "e.ntu.edu.sg"
    microsoft_extra_tenant_ids = ["9f8e7d6c-5b4a-4392-8180-7f6e5d4c3b2a"]
  }

  expect_failures = [var.microsoft_extra_tenant_ids]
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

