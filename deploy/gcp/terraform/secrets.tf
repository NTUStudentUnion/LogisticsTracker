# Secret Manager. Cloud Run reads the secrets through secret references (never as plain values in the
# service definition), always at version "latest", so a new version reaches the application the next time
# an instance starts. Each workload is given only the secrets it uses, and only the account it runs as
# may read them (the locals before the last two resources say which; the web service and the two jobs run as two accounts).
#
#   secret-key               Django's SECRET_KEY. Generated here.
#   database-password        the PostgreSQL password of the application's user (DB_PASSWORD). Generated here.
#   microsoft-client-certificate  the private key and certificate the application signs in to the Entra app
#                            registration with (MS_CLIENT_CERTIFICATE, one PEM text; a certificate, never a
#                            client secret), used by Microsoft sign-in only (mail does not use it). NOT
#                            generated: the operator makes the key pair and adds it by hand (`gcloud secrets
#                            versions add`), so the private key never enters Terraform's state, its variables
#                            or this repository; only the certificate is uploaded to the app registration.
#   smtp-password            the SMTP password (SMTP_PASSWORD; Amazon SES: the password derived from an IAM
#                            user's secret access key). Added by hand, like the Microsoft one.
#
# The two generated values are in Terraform's state in plain text (random_password, and the secret
# versions that carry them), so the state bucket must be private, versioned and limited to the people
# who run Terraform (README.md, "Bootstrap"). Rotating one means tainting its random_password and
# applying, then redeploying: README.md, "Rotating a secret".

resource "random_password" "secret_key" {
  length  = 64
  special = false
}

resource "random_password" "database" {
  length  = 32
  special = false
}

resource "google_secret_manager_secret" "secret_key" {
  secret_id = "${var.name}-secret-key"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_version" "secret_key" {
  secret      = google_secret_manager_secret.secret_key.id
  secret_data = random_password.secret_key.result
}

resource "google_secret_manager_secret" "database_password" {
  secret_id = "${var.name}-database-password"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_version" "database_password" {
  secret      = google_secret_manager_secret.database_password.id
  secret_data = random_password.database.result
}

# An empty container, for a value only the operator has.
resource "google_secret_manager_secret" "microsoft_client_certificate" {
  secret_id = "${var.name}-microsoft-client-certificate"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

# A Cloud Run revision that references a secret with no versions does not start, and the first
# revision has to start before the operator can run the pipeline that makes the rest of the setup
# possible. So the container gets one placeholder version, which is not a credential and which the
# real value (a newer version, and so "latest") replaces. Once it has, `microsoft_certificate_placeholder =
# false` removes this resource, so that Terraform can never put the placeholder back as the newest
# version, which it would if someone destroyed version 1 by hand while this resource still existed.
resource "google_secret_manager_secret_version" "microsoft_client_certificate_placeholder" {
  count = var.microsoft_certificate_placeholder ? 1 : 0

  secret      = google_secret_manager_secret.microsoft_client_certificate.id
  secret_data = "placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add"
}

# An empty container, for a value only the operator has: the SMTP password of the mail service.
resource "google_secret_manager_secret" "smtp_password" {
  secret_id = "${var.name}-smtp-password"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

# The same placeholder and the same reasons as for the Microsoft sign-in certificate, above.
resource "google_secret_manager_secret_version" "smtp_password_placeholder" {
  count = var.smtp_secret_placeholder ? 1 : 0

  secret      = google_secret_manager_secret.smtp_password.id
  secret_data = "placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add"
}

locals {
  # Every secret the application reads, by the environment variable it arrives in.
  secrets = {
    SECRET_KEY            = google_secret_manager_secret.secret_key
    DB_PASSWORD           = google_secret_manager_secret.database_password
    MS_CLIENT_CERTIFICATE = google_secret_manager_secret.microsoft_client_certificate
    SMTP_PASSWORD         = google_secret_manager_secret.smtp_password
  }

  # Which workload reads which secret, worked out from the code (the test in
  # backend/apps/core/tests/test_deploy_contract.py reads the code to hold these to it):
  #
  #   SECRET_KEY, DB_PASSWORD  every workload: Django refuses to start without SECRET_KEY, and each one
  #                            uses the database.
  #   MS_CLIENT_CERTIFICATE         the web service only. Microsoft sign-in (apps/accounts/microsoft.py, called
  #                            by the sign-in views) is the one reader.
  #   SMTP_PASSWORD            the worker job only. Mail is delivered by the worker (`deliver_pending`,
  #                            called only by `run_worker`); the web service queues it and never sends.
  #                            The migrate job, which runs `migrate` and `seed_defaults`, sends nothing.
  #
  # Neither the Microsoft sign-in certificate nor the SMTP password is checked when the application starts
  # (settings.py defaults both to blank), so no start-up check needed loosening for a workload without it.
  web_secret_names     = ["SECRET_KEY", "DB_PASSWORD", "MS_CLIENT_CERTIFICATE"]
  migrate_secret_names = ["SECRET_KEY", "DB_PASSWORD"]
  worker_secret_names  = ["SECRET_KEY", "DB_PASSWORD", "SMTP_PASSWORD"]

  web_secrets     = { for name in local.web_secret_names : name => local.secrets[name] }
  migrate_secrets = { for name in local.migrate_secret_names : name => local.secrets[name] }
  worker_secrets  = { for name in local.worker_secret_names : name => local.secrets[name] }

  # What the jobs' account may read: the union of its two jobs' secrets. (Both jobs run as it, so the
  # migrate job's container could read the SMTP password through the API although it is not given it;
  # the migrate job is not reachable from the internet, and a separate account for it would buy little.)
  jobs_secrets = merge(local.migrate_secrets, local.worker_secrets)
}

# Two accounts read the secrets, each only its own, and the role is granted on each secret, not on the
# project: the web service's account reads three (not the SMTP password) and the jobs' account reads
# three (not the Microsoft sign-in certificate). The pipeline's account holds no secret access at all.
resource "google_secret_manager_secret_iam_member" "runtime_accessor" {
  for_each = local.web_secrets

  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}

resource "google_secret_manager_secret_iam_member" "jobs_accessor" {
  for_each = local.jobs_secrets

  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.jobs.member
}
