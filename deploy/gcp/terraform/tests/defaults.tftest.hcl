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
    condition     = var.database_tier == "db-f1-micro" && var.database_version == "POSTGRES_18"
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
}

# One more instance than the default would need 2 x 4 x 2 + 12 = 28 of the 25 connections.
run "one_more_instance_than_the_default_is_refused" {
  command = plan

  variables {
    max_instances = 4
  }

  expect_failures = [google_cloud_run_v2_service.app, check.database_tier_is_not_shared_core]
}
