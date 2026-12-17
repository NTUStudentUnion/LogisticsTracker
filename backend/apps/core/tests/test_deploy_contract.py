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
NOT_SET_BY_TERRAFORM = {
    "SMTP_USE_TLS": "the default (true: STARTTLS) is what Amazon SES's port 587 speaks",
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


def terraform_setting(name: str) -> str:
    """The value of a fixed setting: `local.<name>` in settings.tf, a string or a number."""
    text = read(TERRAFORM / "settings.tf")
    match = re.search(rf'^  {name}\s*=\s*"?([^"\n#]+?)"?\s*(?:#.*)?$', text, re.M)
    assert match, f"settings.tf has no local {name} with a plain value"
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
    web = re.search(r"web_env = merge\(\s*local\.plain_env,(.*?)\n  \)", cloud_run, re.S)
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
    # (`_telegram_secret("NAME", minimum)` reads a secret from the environment by its name.)
    reads = r"env(?:\.str|\.get)?|environ\.get|_number|_telegram_secret"
    call = rf"""(?:{reads})\(\s*['"]([A-Z][A-Z0-9_]+)['"]"""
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
        "GCP_CANDIDATE_TAG": "local.candidate_tag",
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


# --- which workload gets which secret -------------------------------------------------------------


def secret_names(workload: str) -> set[str]:
    """The names in `local.<workload>_secret_names` of secrets.tf."""
    text = read(TERRAFORM / "secrets.tf")
    match = re.search(rf"{workload}_secret_names\s*=\s*\[(.*?)\]", text, re.S)
    assert match, f"secrets.tf has no {workload}_secret_names: update this test"
    return set(re.findall(r'"([A-Z][A-Z0-9_]+)"', match.group(1)))


def web_secrets_given(webhook_enabled: bool) -> set[str]:
    """What the web service is given, with `telegram_webhook_enabled` true or false.

    secrets.tf builds `local.web_secrets` as `concat(web_secret_names, var.telegram_webhook_enabled
    ? web_webhook_secret_names : [])`: the always list plus, only with the switch, the webhook
    secrets and the bot token. The expression's shape is checked as written, so a different way of
    building it fails here and is not silently read as the old one; each case is then worked out
    from the two lists.
    """
    text = read(TERRAFORM / "secrets.tf")
    comprehension = (
        r"^  web_secrets\s*=\s*\{ for name in (.*?) : name => local\.secrets\[name\] \}$"
    )
    match = re.search(comprehension, text, re.M)
    assert match, "secrets.tf no longer builds local.web_secrets in this way: update this test"
    expected = (
        r"concat\(local\.web_secret_names, "
        r"var\.telegram_webhook_enabled \? local\.web_webhook_secret_names : \[\]\)"
    )
    assert re.fullmatch(expected, match.group(1)), (
        f"local.web_secrets is no longer the always list plus the webhook list behind "
        f"telegram_webhook_enabled: update this test ({match.group(1)!r})"
    )
    always, added = secret_names("web"), secret_names("web_webhook")
    assert not always & added, "a secret is in both of the web service's lists"
    return always | added if webhook_enabled else always


def backend_code() -> dict[str, str]:
    """The application's own code (not its tests or migrations), by path relative to backend/."""
    backend = ROOT / "backend"
    return {
        str(path.relative_to(backend)).replace("\\", "/"): read(path)
        for path in backend.rglob("*.py")
        if "tests" not in path.parts
        and "migrations" not in path.parts
        and ".venv" not in path.parts
        and path.name not in {"conftest.py"}
    }


def test_each_secret_goes_only_to_the_workloads_that_read_it():
    migrate, worker = secret_names("migrate"), secret_names("worker")
    # The web service's secrets depend on `telegram_webhook_enabled`, so both cases are held to
    # the rules: `web` is what it has by default (the switch off), `web_webhook` with it on.
    web, web_webhook = web_secrets_given(False), web_secrets_given(True)
    everything = terraform_secrets()
    assert web_webhook | migrate | worker == everything, (
        "a secret no workload is given (in either mode), or one that is unknown"
    )
    assert web <= web_webhook, "turning the webhook on must only add to the web service's secrets"
    # Django will not start without these, and every workload uses the database.
    assert {"SECRET_KEY", "DB_PASSWORD"} <= web & migrate & worker
    # Microsoft sign-in is a web-only thing: the one reader of the sign-in certificate is below.
    assert "MS_CLIENT_CERTIFICATE" in web
    assert "MS_CLIENT_CERTIFICATE" not in migrate | worker
    # Only the worker delivers mail; the web service and `migrate` never send.
    assert "SMTP_PASSWORD" in worker
    assert "SMTP_PASSWORD" not in web_webhook | migrate
    # The Telegram bot. The gateway secret (and the previous one kept for a rotation) is the proof
    # that an update came from Telegram on Serverless, and "Log in with Telegram" runs in web
    # requests: both are the web service's, in both modes, and no job holds them.
    for name in ("TELEGRAM_GATEWAY_SECRET", "TELEGRAM_GATEWAY_SECRET_PREVIOUS"):
        assert name in web, name
        assert name not in migrate | worker, name
    assert "TELEGRAM_OIDC_CLIENT_SECRET" in web
    assert "TELEGRAM_OIDC_CLIENT_SECRET" not in migrate | worker
    # The webhook (a second way to host the bot): the webhook secret, and its previous value kept
    # for a rotation, are the proof that an update came from Telegram, and they are the web
    # service's alone and only when the switch is on. A job never holds either.
    webhook_secrets = {"TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_WEBHOOK_SECRET_PREVIOUS"}
    assert webhook_secrets <= web_webhook
    assert not webhook_secrets & web, "the switch is off and the web service holds a webhook secret"
    assert not webhook_secrets & (migrate | worker), "a job must never hold a webhook secret"
    # The bot token can send messages as the bot. The worker always holds it (it pushes the
    # notifications). The web service holds it ONLY in webhook mode, where the site itself sends
    # the bot's replies; with the switch off the one workload the internet reaches holds no token.
    # `migrate` never does.
    assert "TELEGRAM_BOT_TOKEN" in worker
    assert "TELEGRAM_BOT_TOKEN" not in migrate
    assert "TELEGRAM_BOT_TOKEN" not in web, "the switch is off and the web service holds the token"
    assert "TELEGRAM_BOT_TOKEN" in web_webhook
    # So the switch adds exactly those three to the web service, and nothing else.
    assert web_webhook - web == webhook_secrets | {"TELEGRAM_BOT_TOKEN"}


def terraform_secrets() -> set[str]:
    text = read(TERRAFORM / "secrets.tf")
    block = re.search(r"\n  secrets = \{(.*?)\n  \}", text, re.S)
    assert block, "secrets.tf no longer has local.secrets: update this test"
    return set(re.findall(r"^\s+([A-Z][A-Z0-9_]+)\s*=", block.group(1), re.M))


def test_the_microsoft_client_certificate_is_read_only_by_sign_in():
    readers = {path for path, code in backend_code().items() if "MS_CLIENT_CERTIFICATE" in code} - {
        "config/settings.py"
    }
    assert readers == {"apps/accounts/microsoft.py"}, readers
    # ... and Microsoft sign-in is reached from web requests only, never by a job or the worker.
    users = {path for path, code in backend_code().items() if "microsoft.is_configured" in code}
    assert all(path.endswith("_views.py") for path in users), users


def test_the_smtp_password_is_read_only_where_mail_is_sent_and_only_the_worker_sends():
    code = backend_code()
    readers = {path for path, text in code.items() if "SMTP_PASSWORD" in text}
    assert readers == {"config/settings.py"}, readers
    # Delivery (the only thing that opens the SMTP connection) is called by the worker alone. (The
    # two modules that define a `deliver_pending` of their own, the email one and the Telegram
    # outbox's, are not callers; the Telegram one is held to the same rule in the next test.)
    callers = {
        path
        for path, text in code.items()
        if re.search(r"\b(deliver_pending|deliver_one)\(", text)
        and path not in {"apps/notifications/service.py", "apps/telegram/outbox.py"}
    }
    assert callers == {"apps/notifications/management/commands/run_worker.py"}, callers
    # Nothing else sends a message (a view that mailed directly would need the password).
    senders = {
        path
        for path, text in code.items()
        if re.search(r"\bsend_mail\(|\bemail\.send\(\)|get_connection\(|get_mailer\(", text)
    }
    assert senders <= {"apps/notifications/transports.py"}, senders


def test_the_telegram_bot_token_is_read_only_where_messages_are_sent_and_only_the_worker_sends():
    """The worker sends the notifications; the web service sends only a webhook's replies.

    The bot token is the worker job's (secrets.tf) and, only with `telegram_webhook_enabled`, the
    web service's too (the previous test holds the secrets to the plan). So the code that uses it
    has to be exactly: the Bot API client, the outbox (the worker's notifications), the webhook's
    replies (reached from the webhook view alone, which answers 503 without a token) and the
    operator's `telegram_webhook` command (run by hand, never as a job).
    """
    code = backend_code()
    readers = {path for path, text in code.items() if "settings.TELEGRAM_BOT_TOKEN" in text}
    assert readers == {"apps/telegram/botapi.py"}, readers
    # Only the Bot API client uses the token, and only these modules call that client.
    send = r"\bbotapi\.(call|send_message)\("
    senders = {path for path, text in code.items() if re.search(send, text)}
    assert senders == {
        "apps/telegram/outbox.py",
        "apps/telegram/replies.py",
        "apps/telegram/management/commands/telegram_webhook.py",
    }, senders
    # Delivery is called by the worker alone (the web service queues a message and never sends it).
    deliver = r"apps\.telegram\.outbox import deliver_pending|\boutbox\.deliver_pending\("
    callers = {path for path, text in code.items() if re.search(deliver, text)}
    assert callers == {"apps/notifications/management/commands/run_worker.py"}, callers
    # The webhook's replies are sent from the web request only: one module uses them, and it is
    # the webhook view, not anything a job runs (a job is not given the token in every mode).
    replies = r"apps\.telegram\.replies\b|from \. import .*\breplies\b|from \.replies import"
    users = {path for path, text in code.items() if re.search(replies, text)}
    assert users == {"apps/telegram/webhook.py"}, users
    webhook = r"apps\.telegram\.(webhook|replies)\b|from \. import .*\b(webhook|replies)\b"
    for path in (
        "apps/notifications/management/commands/run_worker.py",
        "apps/telegram/jobs.py",
        "apps/telegram/outbox.py",
    ):
        assert not re.search(webhook, code[path]), f"{path} reaches the webhook or its replies"
    # `telegram_webhook set` needs the webhook secret, which no job holds: it must never be a Cloud
    # Run job's command or a Scheduler target (the operator runs it from their own side). A job's
    # arguments are quoted strings, so a quoted `telegram_webhook` is a job running it (the words in
    # a description are not).
    as_a_job = r"[\"']telegram_webhook[\"']|manage\.py,\s*telegram_webhook\b"
    for tf in TERRAFORM.glob("*.tf"):
        assert not re.search(as_a_job, read(tf)), f"{tf.name} runs telegram_webhook as a job"


def test_the_gateway_webhook_and_login_secrets_are_read_only_where_the_web_service_uses_them():
    """The gateway, webhook and login client secrets are the web service's alone (secrets.tf)."""
    code = backend_code()
    gateway = {path for path, text in code.items() if "settings.TELEGRAM_GATEWAY_SECRET" in text}
    assert gateway == {"apps/telegram/gateway.py"}, gateway
    login = {path for path, text in code.items() if "settings.TELEGRAM_OIDC_CLIENT_SECRET" in text}
    assert login == {"apps/telegram/oidc.py"}, login
    # The webhook secret (and the previous one kept for a rotation) is read by the webhook view and
    # nothing else: not the replies, not the operator's command (which asks the view's module for
    # the current value instead of reading the setting), and not the Bot API client.
    webhook = {path for path, text in code.items() if "settings.TELEGRAM_WEBHOOK_SECRET" in text}
    assert webhook == {"apps/telegram/webhook.py"}, webhook
    # None of these modules is reached from the worker: the worker's code (run_worker, the scheduled
    # jobs) must not import the gateway, the webhook, the webhook's replies or the login flow, or a
    # job would need a secret it is not given.
    imports = (
        r"apps\.telegram\.(gateway|webhook|replies|oidc)\b"
        r"|from \. import .*\b(gateway|webhook|replies|oidc)\b"
        r"|from \.(gateway|webhook|replies|oidc) import"
    )
    for path in (
        "apps/notifications/management/commands/run_worker.py",
        "apps/telegram/jobs.py",
        "apps/telegram/outbox.py",
        "apps/telegram/notify.py",
    ):
        assert not re.search(imports, code.get(path, "")), path


def test_the_bot_username_rule_in_terraform_is_the_one_the_settings_enforce():
    # A plan that accepted a username the application refuses at start-up would create a revision
    # that never becomes ready, so the two rules are the same expression (Terraform's allows blank).
    settings = read(ROOT / "backend" / "config" / "settings.py")
    in_python = re.search(r'^_TELEGRAM_USERNAME = re\.compile\(r"\^(.*)\$"\)', settings, re.M)
    in_terraform = re.search(
        r'can\(regex\("\^\((.*)\)\?\$", var\.telegram_bot_username\)\)',
        read(TERRAFORM / "variables.tf"),
    )
    assert in_python and in_terraform, "settings.py or variables.tf changed shape: update this test"
    assert in_terraform.group(1) == in_python.group(1), (
        "telegram_bot_username in variables.tf must accept what _TELEGRAM_USERNAME in "
        "backend/config/settings.py accepts, and nothing else: change both together"
    )


def test_the_jobs_are_not_given_the_web_services_account_or_the_other_way_round():
    run = read(TERRAFORM / "cloud_run.tf")
    service = re.search(r'resource "google_cloud_run_v2_service" "app" \{.*?\n\}\n', run, re.S)
    migrate = re.search(r'resource "google_cloud_run_v2_job" "migrate" \{.*?\n\}\n', run, re.S)
    worker = re.search(r'resource "google_cloud_run_v2_job" "worker" \{.*?\n\}\n', run, re.S)
    assert service and migrate and worker, "cloud_run.tf changed shape: update this test"
    assert (
        "service_account                  = google_service_account.runtime.email"
        in service.group(0)
    )
    for job in (migrate, worker):
        assert "service_account = google_service_account.jobs.email" in job.group(0)
    assert "for_each = local.web_secrets" in service.group(0)
    assert "for_each = local.migrate_secrets" in migrate.group(0)
    assert "for_each = local.worker_secrets" in worker.group(0)


# --- the probes ---------------------------------------------------------------------------------


def test_the_probe_paths_are_ones_the_application_answers_for_any_host():
    # The startup and liveness probes carry a Host that Cloud Run does not document. Django answers
    # a Host that is not in ALLOWED_HOSTS with 400 on every path but these
    # (apps/core/middleware.py), so a probe on any other path could fail a healthy instance.
    for variable in ("health_check_path", "liveness_check_path"):
        assert terraform_setting(variable) in HEALTH_PATHS, variable


def test_the_liveness_probe_does_not_ask_the_database():
    # A database outage must not make Cloud Run restart every healthy instance.
    assert terraform_setting("liveness_check_path") == "/api/live"
    assert terraform_setting("health_check_path") == "/api/health"


def test_cloud_run_does_not_end_a_request_before_gunicorn_would():
    # request_timeout_seconds was a variable with a floor of 120; it is fixed now (settings.tf), so
    # what it must not be shorter than is checked here, against gunicorn.conf.py's default.
    conf = read(ROOT / "deploy" / "gcp" / "gunicorn.conf.py")
    gunicorn = re.search(r'^timeout = _number\("GUNICORN_TIMEOUT", (\d+)', conf, re.M)
    assert gunicorn, "gunicorn.conf.py no longer sets its timeout this way: update this test"
    assert int(terraform_setting("request_timeout_seconds")) >= int(gunicorn.group(1))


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
