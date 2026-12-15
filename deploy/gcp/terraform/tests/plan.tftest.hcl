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
    condition     = toset([for e in google_cloud_run_v2_service.app.template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE"])
    error_message = "The web service gets SECRET_KEY, DB_PASSWORD and the Microsoft sign-in certificate as secret references, and not the SMTP password: it queues mail and never sends it."
  }

  assert {
    condition     = toset([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD"])
    error_message = "The migrate job gets SECRET_KEY and DB_PASSWORD only: it migrates and seeds, signs nobody in and sends nothing."
  }

  assert {
    condition     = toset([for e in google_cloud_run_v2_job.worker.template[0].template[0].containers[0].env : e.name if length(e.value_source) > 0]) == toset(["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD"])
    error_message = "The worker job gets SECRET_KEY, DB_PASSWORD and the SMTP password, and not the Microsoft sign-in certificate: it sends mail and signs nobody in."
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
    condition     = toset(keys(google_secret_manager_secret_iam_member.runtime_accessor)) == toset(["SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE"]) && toset([for m in google_secret_manager_secret_iam_member.runtime_accessor : m.member]) == toset(["serviceAccount:logistics-tracker-run@demo-project.iam.gserviceaccount.com"])
    error_message = "The web service's account may read exactly its three secrets, and not the SMTP password."
  }

  assert {
    condition     = toset(keys(google_secret_manager_secret_iam_member.jobs_accessor)) == toset(["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD"]) && toset([for m in google_secret_manager_secret_iam_member.jobs_accessor : m.member]) == toset(["serviceAccount:logistics-tracker-jobs@demo-project.iam.gserviceaccount.com"])
    error_message = "The jobs' account may read exactly its three secrets, and not the Microsoft sign-in certificate."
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
    microsoft_tenant_id        = "d8f2c979-6ca1-41d6-92d5-7b3fd1f5f8c9"
    microsoft_extra_tenant_ids = ["15ce9348-be2a-462b-8fc0-e1765a9b204a", "11111111-2222-3333-4444-555555555555"]
  }

  assert {
    condition     = local.web_env.MS_EXTRA_TENANT_IDS == "15ce9348-be2a-462b-8fc0-e1765a9b204a,11111111-2222-3333-4444-555555555555"
    error_message = "The extra tenants should reach the application as MS_EXTRA_TENANT_IDS, comma-separated."
  }
}

run "no_extra_tenants_leaves_the_variable_out" {
  command = plan

  variables {
    microsoft_tenant_id = "d8f2c979-6ca1-41d6-92d5-7b3fd1f5f8c9"
  }

  assert {
    condition     = !contains(keys(local.web_env), "MS_EXTRA_TENANT_IDS")
    error_message = "With no extra tenants MS_EXTRA_TENANT_IDS is left out of the environment."
  }
}

run "refuses_an_alias_or_a_domain_as_an_extra_tenant" {
  command = plan

  variables {
    microsoft_tenant_id        = "d8f2c979-6ca1-41d6-92d5-7b3fd1f5f8c9"
    microsoft_extra_tenant_ids = ["organizations", "e.ntu.edu.sg"]
  }

  expect_failures = [var.microsoft_extra_tenant_ids]
}

run "refuses_extra_tenants_next_to_a_home_tenant_that_is_not_an_id" {
  command = plan

  variables {
    microsoft_tenant_id        = "e.ntu.edu.sg"
    microsoft_extra_tenant_ids = ["15ce9348-be2a-462b-8fc0-e1765a9b204a"]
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

