# Secret Manager. Cloud Run reads all three through secret references (never as plain values in the
# service definition), always at version "latest", so a new version reaches the application the next time
# an instance starts. Only the runtime service account may read them.
#
#   secret-key               Django's SECRET_KEY. Generated here.
#   database-password        the PostgreSQL password of the application's user (DB_PASSWORD). Generated here.
#   microsoft-client-secret  the Entra app registration's client secret (MS_CLIENT_SECRET). NOT generated:
#                            its value comes from Microsoft, and the operator adds it by hand
#                            (`gcloud secrets versions add`), so the real value never enters Terraform's
#                            state, its variables or this repository.
#   smtp-password            the SMTP password (SMTP_PASSWORD), for email_transport = "smtp" (Amazon SES: the
#                            password derived from an IAM user's secret access key). Added by hand, like the
#                            Microsoft one; with email_transport = "graph" it stays a placeholder.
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
resource "google_secret_manager_secret" "microsoft_client_secret" {
  secret_id = "${var.name}-microsoft-client-secret"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

# A Cloud Run revision that references a secret with no versions does not start, and the first
# revision has to start before the operator can run the pipeline that makes the rest of the setup
# possible. So the container gets one placeholder version, which is not a credential and which the
# real value (a newer version, and so "latest") replaces. Once it has, `microsoft_secret_placeholder =
# false` removes this resource, so that Terraform can never put the placeholder back as the newest
# version, which it would if someone destroyed version 1 by hand while this resource still existed.
resource "google_secret_manager_secret_version" "microsoft_client_secret_placeholder" {
  count = var.microsoft_secret_placeholder ? 1 : 0

  secret      = google_secret_manager_secret.microsoft_client_secret.id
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

# The same placeholder and the same reasons as for the Microsoft client secret, above.
resource "google_secret_manager_secret_version" "smtp_password_placeholder" {
  count = var.smtp_secret_placeholder ? 1 : 0

  secret      = google_secret_manager_secret.smtp_password.id
  secret_data = "placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add"
}

locals {
  # Every secret the application reads, by the environment variable it arrives in.
  secrets = {
    SECRET_KEY       = google_secret_manager_secret.secret_key
    DB_PASSWORD      = google_secret_manager_secret.database_password
    MS_CLIENT_SECRET = google_secret_manager_secret.microsoft_client_secret
    SMTP_PASSWORD    = google_secret_manager_secret.smtp_password
  }
}

# Only the runtime account reads them, and only these four: the role is granted on each secret,
# not on the project. (The pipeline's account holds no secret access at all.)
resource "google_secret_manager_secret_iam_member" "runtime_accessor" {
  for_each = local.secrets

  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}
