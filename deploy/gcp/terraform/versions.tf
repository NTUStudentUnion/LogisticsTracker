# Terraform and provider versions.
#
# `required_version` is the oldest Terraform that understands everything used here (variable
# validation that reads other variables needs 1.9); the upper bound keeps a future major release from
# being picked up by accident. The providers are held to one major version: a new major version of the
# google provider renames and removes arguments, and is adopted by changing this file on purpose.
# `.terraform.lock.hcl` (committed) pins the exact versions and their checksums.
terraform {
  required_version = ">= 1.9.0, < 2.0.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.13"
    }
  }

  # The state lives in a Cloud Storage bucket that is created once, by hand, before the first
  # `terraform init` (README.md, "Bootstrap"). The bucket name is not written here so that no
  # project-specific value is committed: pass it at init time,
  #
  #   terraform init -backend-config="bucket=STATE_BUCKET" -backend-config="prefix=logistics-tracker"
  #
  # or put those two lines in a `backend.hcl` (git-ignored) and use `-backend-config=backend.hcl`.
  # `terraform init -backend=false` (what CI runs to validate) needs neither.
  backend "gcs" {}
}
