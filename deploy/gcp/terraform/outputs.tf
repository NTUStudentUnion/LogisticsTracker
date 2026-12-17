# Everything an operator needs after `terraform apply`. Nothing here is secret: the generated secrets
# are not output (they are in Secret Manager and, in plain text, in the state file; see secrets.tf).

locals {
  artifact_registry_host = "${google_artifact_registry_repository.images.location}-docker.pkg.dev"
  artifact_registry_path = "${local.artifact_registry_host}/${google_artifact_registry_repository.images.project}/${google_artifact_registry_repository.images.repository_id}"

  # The repository variables the Deploy workflow reads (Settings > Secrets and variables > Actions >
  # Variables). They are variables, not secrets: none is a credential, and being able to read them
  # does not let anyone deploy (that needs a workflow that Google's provider accepts).
  github_repository_variables = {
    GCP_PROJECT_ID                 = var.project_id
    GCP_REGION                     = var.region
    GCP_WORKLOAD_IDENTITY_PROVIDER = google_iam_workload_identity_pool_provider.github.name
    GCP_SERVICE_ACCOUNT            = google_service_account.deployer.email
    GCP_ARTIFACT_REPOSITORY        = google_artifact_registry_repository.images.repository_id
    GCP_SERVICE                    = google_cloud_run_v2_service.app.name
    GCP_MIGRATE_JOB                = google_cloud_run_v2_job.migrate.name
    GCP_WORKER_JOB                 = google_cloud_run_v2_job.worker.name
    GCP_CANDIDATE_TAG              = local.candidate_tag
  }
}

output "github_repository_variables" {
  description = "The repository variables for the Deploy workflow, one NAME=value per line, ready to paste into Settings > Secrets and variables > Actions > Variables of the repository (or save to a file and run `gh variable set --env-file FILE`). GCP_ARTIFACT_REPOSITORY is the repository's ID: the image path is REGION-docker.pkg.dev/PROJECT_ID/GCP_ARTIFACT_REPOSITORY/IMAGE. GCP_CANDIDATE_TAG is the traffic tag the smoke test's host name must use (ALLOWED_HOSTS has it). Print with: terraform output -raw github_repository_variables"
  value       = join("\n", [for name, value in local.github_repository_variables : "${name}=${value}"])
}

output "service_url" {
  description = "The service's run.app address as Cloud Run reports it (the application's public address may be different: see public_base_url)."
  value       = google_cloud_run_v2_service.app.uri
}

output "public_base_url" {
  description = "What the application is told its address is (PUBLIC_BASE_URL). Sign-in, cookies and links in emails use it."
  value       = local.public_base_url
}

output "microsoft_redirect_uri" {
  description = "Register this as a Web redirect URI on the Entra app registration (Authentication > Add a platform > Web). Microsoft refuses sign-in from an address that is not listed. Register it again if public_base_url or custom_domain changes."
  value       = "${local.public_base_url}/api/auth/microsoft/callback"
}

output "telegram_login_redirect_uri" {
  description = "Register this as the Allowed URL under Login Widget in @BotFather (PUBLIC_BASE_URL plus /api/auth/telegram/callback), for \"Log in with Telegram\". Only needed when telegram_oidc_client_id is set. Register it again if public_base_url or custom_domain changes."
  value       = "${local.public_base_url}/api/auth/telegram/callback"
}

output "telegram_gateway_url" {
  description = "The address the Telegram Serverless bot posts every update to (PUBLIC_BASE_URL plus /api/telegram/gateway): give it to the bot's configure task (telegram-bot/README.md). Not a secret: the gateway answers only a request that carries the gateway secret. Give the bot the new address if public_base_url or custom_domain changes."
  value       = "${local.public_base_url}/api/telegram/gateway"
}

output "telegram_webhook_url" {
  description = "The address Telegram posts every update to when the bot is hosted as a webhook straight to the site (PUBLIC_BASE_URL plus /api/telegram/webhook), only used with telegram_webhook_enabled = true. Register it with Telegram by running `python manage.py telegram_webhook set` on your own side, with the webhook secret and the bot token in its environment: not as a Cloud Run job, so that no job holds the webhook secret (deploy/gcp/README.md, section 17). Not a secret: the endpoint answers only a request that carries the webhook secret token. Run the command again if public_base_url or custom_domain changes."
  value       = "${local.public_base_url}/api/telegram/webhook"
}

output "allowed_hosts" {
  description = "The host names the application accepts (ALLOWED_HOSTS)."
  value       = local.allowed_hosts
}

output "artifact_registry_path" {
  description = "Where images are pushed: REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY. Append /IMAGE:TAG."
  value       = local.artifact_registry_path
}

output "runtime_service_account" {
  description = "The account the web service runs as."
  value       = google_service_account.runtime.email
}

output "jobs_service_account" {
  description = "The account the migrate and worker jobs (and one-off commands) run as."
  value       = google_service_account.jobs.email
}

output "deployer_service_account" {
  description = "The account the deploy pipeline impersonates (GCP_SERVICE_ACCOUNT)."
  value       = google_service_account.deployer.email
}

output "scheduler_service_account" {
  description = "The account Cloud Scheduler uses to start the worker job."
  value       = google_service_account.scheduler.email
}

output "workload_identity_provider" {
  description = "The full name of the Workload Identity provider (GCP_WORKLOAD_IDENTITY_PROVIDER)."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "workload_identity_attribute_condition" {
  description = "The condition a GitHub Actions token must satisfy to be accepted. Check it says what you expect."
  value       = local.github_attribute_condition
}

output "database_instance_connection_name" {
  description = "The Cloud SQL connection name, PROJECT:REGION:INSTANCE. For the Cloud SQL Auth Proxy when an operator needs a shell on the database."
  value       = google_sql_database_instance.main.connection_name
}

output "database_name" {
  description = "The application's database."
  value       = google_sql_database.app.name
}

output "database_user" {
  description = "The application's database user. The password is in the database_password_secret secret."
  value       = google_sql_user.app.name
}

output "database_max_connections" {
  description = "The max_connections the connection budget was checked against, and the budget the service can use at most."
  value = {
    max_connections    = local.database_max_connections
    connections_needed = local.connections_needed
  }
}

output "photo_bucket" {
  description = "The private Cloud Storage bucket holding the equipment photos."
  value       = google_storage_bucket.photos.name
}

output "secret_ids" {
  description = "The Secret Manager secrets, by what they hold. Add the Microsoft sign-in certificate (a PEM file of the key and certificate) with: gcloud secrets versions add NAME --data-file=FILE --project PROJECT_ID; the SMTP password and each Telegram value with: gcloud secrets versions add NAME --data-file=- --project PROJECT_ID, the value on standard input (never on a command line)."
  value = {
    secret_key                       = google_secret_manager_secret.secret_key.secret_id
    database_password                = google_secret_manager_secret.database_password.secret_id
    microsoft_client_certificate     = google_secret_manager_secret.microsoft_client_certificate.secret_id
    smtp_password                    = google_secret_manager_secret.smtp_password.secret_id
    telegram_gateway_secret          = google_secret_manager_secret.telegram_gateway_secret.secret_id
    telegram_gateway_secret_previous = google_secret_manager_secret.telegram_gateway_secret_previous.secret_id
    telegram_webhook_secret          = google_secret_manager_secret.telegram_webhook_secret.secret_id
    telegram_webhook_secret_previous = google_secret_manager_secret.telegram_webhook_secret_previous.secret_id
    telegram_oidc_client_secret      = google_secret_manager_secret.telegram_oidc_client_secret.secret_id
    telegram_bot_token               = google_secret_manager_secret.telegram_bot_token.secret_id
  }
}

output "worker_schedule" {
  description = "The Cloud Scheduler job that runs the worker, whether it is running, and whether the web service also starts the worker itself when mail is queued (worker_on_demand)."
  value = {
    name      = google_cloud_scheduler_job.worker.name
    region    = google_cloud_scheduler_job.worker.region
    cron      = google_cloud_scheduler_job.worker.schedule
    running   = !google_cloud_scheduler_job.worker.paused
    on_demand = var.worker_on_demand
  }
}

output "dns_records" {
  description = "The DNS records to create for the custom domain mapping (empty unless create_domain_mapping is true). Cloud Run issues the certificate once they exist."
  value = var.create_domain_mapping ? [
    for record in google_cloud_run_domain_mapping.app[0].status[0].resource_records : {
      type = record.type
      name = record.name == "" ? var.custom_domain : record.name
      data = record.rrdata
    }
  ] : []
}
