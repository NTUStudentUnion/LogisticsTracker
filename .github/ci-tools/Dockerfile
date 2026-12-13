# syntax=docker/dockerfile:1.7
#
# The versions of the tools that CI and the documented commands run, written once.
#
# This file is never built into anything that ships. It exists so that Dependabot's `docker` ecosystem,
# which reads literal `FROM image:tag` lines, proposes a pull request when one of these tools has a newer
# release (.github/dependabot.yml names this directory). Nothing else here can be seen by Dependabot: it
# does not read workflow files for images, and it cannot read a version typed in a Markdown file.
#
# Everything that needs one of these tools asks for its image with
#
#   sh .github/ci-tools/image.sh NAME          # the image, as <repository>:<tag>
#   sh .github/ci-tools/image.sh --tag NAME    # just the tag (what setup-terraform wants)
#
# so no workflow, script or document types a version of its own. backend/apps/core/tests/test_tool_pins.py
# fails if one does, and if a tool named here is missing or no longer has a literal tag.
#
# Write each line as `FROM <image>:<tag> AS <name>`, with a literal tag (no ARG, no `latest`). The name is
# what callers ask for. A Terraform bump also has to keep `required_version` in
# deploy/gcp/terraform/versions.tf satisfied (the same test checks it).

# The Terraform command line: `terraform fmt`, `validate`, `test` and `providers lock`.
FROM hashicorp/terraform:1.17.3 AS terraform

# The workflow linter. Its image bundles shellcheck, so the shell inside `run:` is checked as well.
FROM rhysd/actionlint:1.7.12 AS actionlint

# ShellCheck for the deploy scripts.
FROM koalaman/shellcheck:v0.11.0 AS shellcheck
