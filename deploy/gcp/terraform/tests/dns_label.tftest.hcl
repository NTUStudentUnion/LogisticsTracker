# Cloud Run's predictable address for a tagged revision, https://TAG---SERVICE-PROJECTNUMBER.REGION.run.app,
# holds only while its first DNS label (everything before the first dot) is at most 63 characters; past that
# Cloud Run uses a different, unpredictable address, which neither the smoke test nor ALLOWED_HOSTS would
# find. A 12-digit project number cannot get there with the longest name and tag this module accepts, so this
# file mocks a much longer one to show the check does fire.

mock_provider "google" {
  mock_data "google_project" {
    defaults = {
      number = "1234567890123456789"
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

run "a_tag_address_that_fits_is_accepted" {
  command = plan

  variables {
    name          = "logistics-tracker"
    candidate_tag = "candidate"
  }

  assert {
    condition     = length(local.candidate_service_host) < 100
    error_message = "A short name and tag should plan."
  }
}

run "refuses_a_tag_address_too_long_for_a_dns_label" {
  command = plan

  variables {
    name          = "logistics-tracker-ab"
    candidate_tag = "a-rather-long-candidate"
  }

  expect_failures = [google_cloud_run_v2_service.app]
}
