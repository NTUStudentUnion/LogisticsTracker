"""The Google Cloud deployment's moving parts agree with one another.

Three things were written by hand in different places and nothing but a real deployment would show
that they had drifted apart:

* the repository variables the workflows read (`vars.GCP_*`) and the ones Terraform prints;
* the environment Terraform gives Cloud Run and the environment the application reads;
* the paths Cloud Run's probes ask for and the paths the application answers for any `Host`.

These tests read the Terraform, the workflows, `release.sh` and the settings as text. They need the
whole repository, so they are skipped where only `backend/` is mounted (the dev `api` container) and
run in CI, and with the repository mounted (backend/apps/core/AGENTS.md, Testing).
"""

import re
from pathlib import Path

import pytest

from apps.core.middleware import HEALTH_PATHS

ROOT = Path(__file__).resolve().parents[4]
TERRAFORM = ROOT / "deploy" / "gcp" / "terraform"
WORKFLOWS = ROOT / ".github" / "workflows"
pytestmark = pytest.mark.skipif(
    not (TERRAFORM / "outputs.tf").exists() or not (WORKFLOWS / "deploy.yml").exists(),
    reason="deploy/ and .github/ are not mounted here",
)

# Variables the application reads that Terraform need not set, and why. Anything else the code reads
# has to be provided (by Terraform, or by the image's own ENV lines), or this file fails.
GRAPH = "the graph transport is in use"
NOT_SET_BY_TERRAFORM = {
    "SMTP_HOST": GRAPH,
    "SMTP_PORT": GRAPH,
    "SMTP_USER": GRAPH,
    "SMTP_PASSWORD": GRAPH,
    "SMTP_USE_TLS": GRAPH,
    "DATABASE_URL": "Cloud Run uses the DB_* form (setting both is an error)",
    "DB_PORT": "a unix socket has no port",
    "DB_CONN_MAX_AGE": "the default (60 seconds) suits Cloud Run",
    "DEV_LOGIN_ENABLED": "off by default, and ignored while DEBUG is off",
    "MEDIA_ROOT": "photos go to Cloud Storage",
    "WORKER_POLL_SECONDS": "the worker runs as a one-shot job",
    "GUNICORN_TIMEOUT": "the default (120 seconds) is what the request timeout is checked against",
    "GUNICORN_GRACEFUL_TIMEOUT": "the default (8 seconds) fits Cloud Run's ten seconds' notice",
    "GUNICORN_KEEPALIVE": "the default (75 seconds) outlasts Cloud Run's front end",
    "PORT": "Cloud Run sets it (the image defaults it to 8080)",
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def terraform_variable_default(name: str) -> str:
    text = read(TERRAFORM / "variables.tf")
    match = re.search(rf'variable "{name}" \{{.*?\n  default\s*=\s*"([^"]*)"', text, re.S)
    assert match, f"variables.tf has no string variable {name} with a default"
    return match.group(1)


def repository_variables() -> dict[str, str]:
    """Name to expression of `local.github_repository_variables` in outputs.tf."""
    text = read(TERRAFORM / "outputs.tf")
    block = re.search(r"github_repository_variables = \{(.*?)\n  \}", text, re.S)
    assert block, "outputs.tf no longer has local.github_repository_variables"
    found = dict(re.findall(r"^\s+(GCP_[A-Z_]+)\s*=\s*(.+)$", block.group(1), re.M))
    assert found, "no GCP_* variables found in outputs.tf"
    return found


def workflow_variables() -> set[str]:
    names: set[str] = set()
    for workflow in WORKFLOWS.glob("*.yml"):
        names |= set(re.findall(r"\bvars\.([A-Za-z0-9_]+)", read(workflow)))
    return names


def terraform_environment() -> set[str]:
    """Every environment variable and secret name Terraform gives the Cloud Run service or jobs."""
    cloud_run = read(TERRAFORM / "cloud_run.tf")
    plain = re.search(
        r"plain_env = \{\s*for name, value in \{(.*?)\n    \} : name => value", cloud_run, re.S
    )
    web = re.search(r"web_env = merge\(local\.plain_env, \{(.*?)\}\)", cloud_run, re.S)
    secrets = re.search(r"secrets = \{(.*?)\n  \}", read(TERRAFORM / "secrets.tf"), re.S)
    assert plain and web and secrets, "cloud_run.tf or secrets.tf changed shape: update this test"
    names: set[str] = set()
    for block in (plain, web, secrets):
        names |= set(re.findall(r"^\s+([A-Z][A-Z0-9_]+)\s*=", block.group(1), re.M))
    assert {"DEBUG", "SECRET_KEY", "DB_HOST", "DB_PASSWORD", "MEDIA_BACKEND"} <= names
    return names


def image_environment() -> set[str]:
    """The names the Cloud Run image's own ENV lines set."""
    dockerfile = read(ROOT / "deploy" / "gcp" / "Dockerfile")
    continued = re.findall(r"^\s+([A-Z][A-Z0-9_]+)=\S+", dockerfile, re.M)
    return set(continued) | set(re.findall(r"^ENV ([A-Z][A-Z0-9_]+)=", dockerfile, re.M))


def environment_read_by_the_code() -> set[str]:
    sources = [
        ROOT / "backend" / "config" / "settings.py",
        ROOT / "backend" / "config" / "database.py",
        ROOT / "backend" / "config" / "media.py",
        ROOT / "deploy" / "gcp" / "gunicorn.conf.py",
    ]
    code = "\n".join(read(path) for path in sources)
    call = r"""(?:env(?:\.str|\.get)?|environ\.get|_number)\(\s*['"]([A-Z][A-Z0-9_]+)['"]"""
    names = set(re.findall(call, code))
    names |= set(re.findall(r"""^\s+([A-Z][A-Z0-9_]+)=\(""", code, re.M))  # Env(NAME=(type, x))
    names |= set(re.findall(r"""env\[['"]([A-Z][A-Z0-9_]+)['"]\]""", code))
    names |= set(re.findall(r"""['"](DB_[A-Z_]+)['"]""", code))
    known = {"DEBUG", "SECRET_KEY", "DB_HOST", "MEDIA_BACKEND", "WEB_CONCURRENCY"}
    assert known <= names, "the patterns no longer find the names the code reads: update this test"
    return names


# --- the repository variables -------------------------------------------------------------------


def test_every_variable_a_workflow_reads_is_one_terraform_prints():
    read_by_workflows = {name for name in workflow_variables() if name.startswith("GCP_")}
    missing = read_by_workflows - set(repository_variables())
    assert not missing, f"workflows read vars.{sorted(missing)}, which Terraform does not print"


def test_every_variable_terraform_prints_is_read_by_a_workflow():
    unused = set(repository_variables()) - workflow_variables()
    assert not unused, f"Terraform prints {sorted(unused)} but no workflow reads them"


def test_the_variables_mean_what_the_deploy_workflow_and_release_script_use_them_for():
    expected = {
        "GCP_PROJECT_ID": "var.project_id",
        "GCP_REGION": "var.region",
        "GCP_WORKLOAD_IDENTITY_PROVIDER": "google_iam_workload_identity_pool_provider.github.name",
        "GCP_SERVICE_ACCOUNT": "google_service_account.deployer.email",
        "GCP_ARTIFACT_REPOSITORY": "google_artifact_registry_repository.images.repository_id",
        "GCP_SERVICE": "google_cloud_run_v2_service.app.name",
        "GCP_MIGRATE_JOB": "google_cloud_run_v2_job.migrate.name",
        "GCP_WORKER_JOB": "google_cloud_run_v2_job.worker.name",
        "GCP_CANDIDATE_TAG": "var.candidate_tag",
    }
    actual = {name: value.strip() for name, value in repository_variables().items()}
    assert actual == expected


def test_the_deploy_workflow_puts_into_the_environment_what_release_sh_needs():
    deploy = read(WORKFLOWS / "deploy.yml")
    mapping = re.findall(r"^\s+(GCP_[A-Z_]+): \$\{\{ vars\.(GCP_[A-Z_]+) \}\}", deploy, re.M)
    assert all(name == variable for name, variable in mapping), mapping
    provided = {name for name, _ in mapping}
    needed = set(re.findall(r"\b(GCP_[A-Z_]+)\b", read(ROOT / "deploy" / "gcp" / "release.sh")))
    absent = sorted(needed - provided)
    assert not absent, f"release.sh uses {absent}, which deploy.yml does not put in the environment"


# --- the environment ----------------------------------------------------------------------------


def test_everything_terraform_gives_cloud_run_is_read_by_the_application():
    unread = terraform_environment() - environment_read_by_the_code()
    assert not unread, f"Terraform sets {sorted(unread)} but the settings never read them"


def test_everything_the_application_reads_is_provided_or_explained():
    provided = terraform_environment() | image_environment() | set(NOT_SET_BY_TERRAFORM)
    unexplained = environment_read_by_the_code() - provided
    assert not unexplained, (
        f"the settings read {sorted(unexplained)}, which Terraform and the image do not provide: "
        "set it in deploy/gcp/terraform/cloud_run.tf, or say in NOT_SET_BY_TERRAFORM why not"
    )


def test_the_list_of_variables_terraform_need_not_set_names_only_variables_that_exist():
    stale = set(NOT_SET_BY_TERRAFORM) - environment_read_by_the_code() - {"PORT"}
    assert not stale, f"the application no longer reads {sorted(stale)}: remove them from the list"


# --- the probes ---------------------------------------------------------------------------------


def test_the_probe_paths_are_ones_the_application_answers_for_any_host():
    # The startup and liveness probes carry a Host that Cloud Run does not document. Django answers
    # a Host that is not in ALLOWED_HOSTS with 400 on every path but these
    # (apps/core/middleware.py), so a probe on any other path could fail a healthy instance.
    for variable in ("health_check_path", "liveness_check_path"):
        assert terraform_variable_default(variable) in HEALTH_PATHS, variable


def test_the_liveness_probe_does_not_ask_the_database():
    # A database outage must not make Cloud Run restart every healthy instance.
    assert terraform_variable_default("liveness_check_path") == "/api/live"
    assert terraform_variable_default("health_check_path") == "/api/health"


# --- Terraform ----------------------------------------------------------------------------------


def test_every_terraform_local_is_used():
    # A local nothing reads is dead weight that a reader takes for load-bearing: `runtime_ready`
    # listed what a revision must wait for, but a `depends_on` cannot read a local, so each resource
    # names the list itself and the local did nothing. `terraform validate` accepts an unused local.
    files = sorted(TERRAFORM.glob("*.tf")) + sorted((TERRAFORM / "tests").glob("*.hcl"))
    text = "\n".join(read(path) for path in files)
    defined: dict[str, str] = {}
    for path in sorted(TERRAFORM.glob("*.tf")):
        for block in re.finditer(r"^locals \{\n(.*?)^\}", read(path), re.S | re.M):
            for name in re.findall(r"^  ([a-z][a-z0-9_]*)\s*=", block.group(1), re.M):
                defined[name] = path.name
    assert len(defined) > 20, "the pattern no longer finds the locals: update this test"
    unused = {
        name: file for name, file in defined.items() if not re.search(rf"\blocal\.{name}\b", text)
    }
    assert not unused, f"locals that nothing uses (remove them): {unused}"
