# Workload Identity Federation: how GitHub Actions gets Google credentials with no key to leak.
#
# A workflow run asks GitHub for an OIDC token (the job needs `permissions: id-token: write`). The token
# says which repository, branch and environment it is for, and GitHub signs it. The google-github-actions/auth
# action sends it to Google's Security Token Service, which checks it against this provider; if the
# provider's attribute condition accepts the claims, Google gives back a federated identity that may
# impersonate the deploy service account (the binding in iam.tf) and so receive a short-lived access
# token. Nothing long-lived is stored in GitHub.
#
# The attribute condition is what keeps other people's workflows out. It is evaluated by Google on
# GitHub's signed claims, before any service account is involved, so a workflow that does not satisfy it
# gets nothing at all:
#
#   repository       equals OWNER/NAME           always
#   repository_id    equals the numeric ID       when github_repository_id is set
#   ref              equals refs/heads/main      always (github_branch in settings.tf)
#   environment      equals ENVIRONMENT          when github_environment is set
#
# (`environment` is in the token only for a job that declares one; for any other job the comparison is
# an error, which Google treats as "refused".) Every part must hold.

locals {
  github_conditions = compact([
    "assertion.repository == \"${var.github_repository}\"",
    var.github_repository_id == null ? "" : "assertion.repository_id == \"${var.github_repository_id}\"",
    "assertion.ref == \"refs/heads/${local.github_branch}\"",
    var.github_environment == null ? "" : "assertion.environment == \"${var.github_environment}\"",
  ])
  github_attribute_condition = join(" && ", local.github_conditions)

  # Google's guidance for deployment pipelines is that every field of the attribute condition also has an
  # attribute mapping ("You must have an attribute mapping for all attribute condition fields"), although
  # its main reference says a condition may read the raw `assertion` without one. Mapping them costs
  # nothing and removes the doubt, so each claim the condition above uses is mapped. The two optional
  # ones are mapped only when the condition uses them: a claim that is missing from a token makes the
  # mapping fail, and a job without an environment must not be refused for that reason alone if
  # github_environment has been switched off.
  github_attribute_mapping = merge(
    {
      "google.subject"             = "assertion.sub"
      "attribute.repository"       = "assertion.repository"
      "attribute.repository_owner" = "assertion.repository_owner"
      "attribute.ref"              = "assertion.ref"
    },
    var.github_repository_id == null ? {} : { "attribute.repository_id" = "assertion.repository_id" },
    var.github_environment == null ? {} : { "attribute.environment" = "assertion.environment" },
  )
}

# A repository's name can be reused; its numeric ID cannot. If the repository is renamed or deleted,
# someone else can create OWNER/NAME again, push a workflow to a main branch, declare
# `environment: production` (GitHub creates an environment the first time a workflow names it) and satisfy
# every other part of the condition. They could then act as the deploy account and run any image as the
# application's service accounts, which between them read the database, the secrets and every photo.
#
# It is a warning and not a required variable on purpose: the ID cannot be asked for before the repository
# exists, a refusal here would block the bootstrap of a project whose repository is still being created, and
# an operator who has thought about it may accept the name alone. A plan prints it every time until it is set.
check "workload_identity_pins_the_repository_id" {
  assert {
    condition     = var.github_repository_id != null
    error_message = "github_repository_id is not set, so the Workload Identity condition identifies the repository by its name only. A name can be reused: if ${var.github_repository} is ever renamed or deleted, whoever creates a repository with that name can satisfy the rest of the condition (the branch, and the environment, which GitHub creates the first time a workflow names it) and act as the deploy account, and so run any image as the application, which reads the database, the secrets and every photo. Set github_repository_id to the repository's numeric ID: gh api repos/${var.github_repository} --jq .id (README.md, \"What a GitHub workflow must satisfy\")."
  }
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = var.workload_identity_pool_id # still a variable: pool IDs are unique in a project
  display_name              = "GitHub Actions"
  description               = "Identities of GitHub Actions workflow runs, exchanged for short-lived Google credentials."

  depends_on = [google_project_service.enabled]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = local.workload_identity_provider_id
  display_name                       = "GitHub Actions"
  description                        = "Accepts OIDC tokens from ${var.github_repository} that satisfy the attribute condition."

  attribute_mapping = local.github_attribute_mapping

  attribute_condition = local.github_attribute_condition

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
    # allowed_audiences is left unset: the default is this provider's own full resource name, which is
    # what google-github-actions/auth sends, and a token minted for anything else is refused.
  }
}
