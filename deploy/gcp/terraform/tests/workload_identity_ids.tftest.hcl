# Workload Identity pool and provider IDs, against Google's documented rules (IAM documentation,
# "Manage workload identity pools and providers"): 4 to 32 lower-case letters, digits and hyphens, and the
# prefix gcp- is reserved for Google and "can't be used in a pool or provider ID". The module also asks for a
# letter or digit at both ends, which is the rule Google gives for the pools that need it and is the
# conservative reading of the general one (which says nothing about hyphens at the ends).
#
# Each run gives one ID to one variable. The refusals name the variable in `expect_failures`; the accepted
# IDs are checked in the planned resources, so a rule that became too strict fails as well as one that became
# too lax.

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
  database_tier        = "db-custom-1-3840"
}

# --- pool ID ---------------------------------------------------------------------------------

run "refuses_a_pool_id_with_the_reserved_gcp_prefix" {
  command = plan

  variables {
    workload_identity_pool_id = "gcp-github"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_the_gcp_prefix_on_a_short_id" {
  command = plan

  variables {
    workload_identity_pool_id = "gcp-ab"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_three_characters" {
  command = plan

  variables {
    workload_identity_pool_id = "abc"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_thirty_three_characters" {
  command = plan

  variables {
    workload_identity_pool_id = "abcdefghijklmnopqrstuvwxyz0123456"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_upper_case" {
  command = plan

  variables {
    workload_identity_pool_id = "GitHub"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_a_leading_hyphen" {
  command = plan

  variables {
    workload_identity_pool_id = "-github"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_a_trailing_hyphen" {
  command = plan

  variables {
    workload_identity_pool_id = "github-"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "refuses_a_pool_id_with_an_underscore" {
  command = plan

  variables {
    workload_identity_pool_id = "git_hub"
  }

  expect_failures = [var.workload_identity_pool_id]
}

run "accepts_a_pool_id_with_four_characters" {
  command = plan

  variables {
    workload_identity_pool_id = "abcd"
  }

  assert {
    condition     = google_iam_workload_identity_pool.github.workload_identity_pool_id == "abcd"
    error_message = "The ID abcd follows Google's rules and must plan."
  }
}

run "accepts_a_pool_id_with_thirty_two_characters" {
  command = plan

  variables {
    workload_identity_pool_id = "abcdefghijklmnopqrstuvwxyz012345"
  }

  assert {
    condition     = google_iam_workload_identity_pool.github.workload_identity_pool_id == "abcdefghijklmnopqrstuvwxyz012345"
    error_message = "The ID abcdefghijklmnopqrstuvwxyz012345 follows Google's rules and must plan."
  }
}

run "accepts_a_pool_id_with_a_leading_digit" {
  command = plan

  variables {
    workload_identity_pool_id = "1github"
  }

  assert {
    condition     = google_iam_workload_identity_pool.github.workload_identity_pool_id == "1github"
    error_message = "The ID 1github follows Google's rules and must plan."
  }
}

run "accepts_a_pool_id_with_a_gcp_lookalike_without_the_hyphen" {
  command = plan

  variables {
    workload_identity_pool_id = "gcpool"
  }

  assert {
    condition     = google_iam_workload_identity_pool.github.workload_identity_pool_id == "gcpool"
    error_message = "The ID gcpool follows Google's rules and must plan."
  }
}

run "accepts_a_pool_id_with_hyphens_inside" {
  command = plan

  variables {
    workload_identity_pool_id = "git-hub--ci"
  }

  assert {
    condition     = google_iam_workload_identity_pool.github.workload_identity_pool_id == "git-hub--ci"
    error_message = "The ID git-hub--ci follows Google's rules and must plan."
  }
}

# --- provider ID -----------------------------------------------------------------------------

run "refuses_a_provider_id_with_the_reserved_gcp_prefix" {
  command = plan

  variables {
    workload_identity_provider_id = "gcp-github"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_the_gcp_prefix_on_a_short_id" {
  command = plan

  variables {
    workload_identity_provider_id = "gcp-ab"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_three_characters" {
  command = plan

  variables {
    workload_identity_provider_id = "abc"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_thirty_three_characters" {
  command = plan

  variables {
    workload_identity_provider_id = "abcdefghijklmnopqrstuvwxyz0123456"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_upper_case" {
  command = plan

  variables {
    workload_identity_provider_id = "GitHub"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_a_leading_hyphen" {
  command = plan

  variables {
    workload_identity_provider_id = "-github"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_a_trailing_hyphen" {
  command = plan

  variables {
    workload_identity_provider_id = "github-"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "refuses_a_provider_id_with_an_underscore" {
  command = plan

  variables {
    workload_identity_provider_id = "git_hub"
  }

  expect_failures = [var.workload_identity_provider_id]
}

run "accepts_a_provider_id_with_four_characters" {
  command = plan

  variables {
    workload_identity_provider_id = "abcd"
  }

  assert {
    condition     = google_iam_workload_identity_pool_provider.github.workload_identity_pool_provider_id == "abcd"
    error_message = "The ID abcd follows Google's rules and must plan."
  }
}

run "accepts_a_provider_id_with_thirty_two_characters" {
  command = plan

  variables {
    workload_identity_provider_id = "abcdefghijklmnopqrstuvwxyz012345"
  }

  assert {
    condition     = google_iam_workload_identity_pool_provider.github.workload_identity_pool_provider_id == "abcdefghijklmnopqrstuvwxyz012345"
    error_message = "The ID abcdefghijklmnopqrstuvwxyz012345 follows Google's rules and must plan."
  }
}

run "accepts_a_provider_id_with_a_leading_digit" {
  command = plan

  variables {
    workload_identity_provider_id = "1github"
  }

  assert {
    condition     = google_iam_workload_identity_pool_provider.github.workload_identity_pool_provider_id == "1github"
    error_message = "The ID 1github follows Google's rules and must plan."
  }
}

run "accepts_a_provider_id_with_a_gcp_lookalike_without_the_hyphen" {
  command = plan

  variables {
    workload_identity_provider_id = "gcpool"
  }

  assert {
    condition     = google_iam_workload_identity_pool_provider.github.workload_identity_pool_provider_id == "gcpool"
    error_message = "The ID gcpool follows Google's rules and must plan."
  }
}

run "accepts_a_provider_id_with_hyphens_inside" {
  command = plan

  variables {
    workload_identity_provider_id = "git-hub--ci"
  }

  assert {
    condition     = google_iam_workload_identity_pool_provider.github.workload_identity_pool_provider_id == "git-hub--ci"
    error_message = "The ID git-hub--ci follows Google's rules and must plan."
  }
}
