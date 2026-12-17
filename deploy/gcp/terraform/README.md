# Terraform for Google Cloud

This directory builds the whole Google Cloud side of LogisticsTracker in one project: the Cloud Run service
and its two jobs, the Cloud SQL database, the private photo bucket, Secret Manager, Artifact Registry, the
Cloud Scheduler job that runs the worker, and the Workload Identity Federation that lets GitHub Actions deploy
without a key. It is the infrastructure only. The application image is built and rolled out by the Deploy
workflow (`.github/workflows/deploy.yml`, `deploy/gcp/release.sh`), and the operations guide (first deployment in
order, releases, rollbacks, one-off commands, break-glass, restores, teardown) is [`../README.md`](../README.md);
this file documents the module: its inputs, its outputs, who may do what, and how to run it.

**Nothing here has been planned or applied against a real Google Cloud project.** It has been checked by
`terraform validate` against the provider's schemas and by `terraform test` against mock providers (see
"Checks"), which proves it is well formed and that its own rules behave, not that Google accepts it. The first
apply will find anything that is wrong; "What has not been verified" lists what to watch for.

## What it creates

| File | Resources |
|---|---|
| `apis.tf` | The Google Cloud APIs the rest needs (`google_project_service`). Left on when the module is destroyed. |
| `artifact_registry.tf` | The Docker repository for the application image, with cleanup policies (keep the newest 5 versions, delete untagged ones after 7 days and anything after 90). |
| `database.tf` | The Cloud SQL for PostgreSQL 18 instance, its database and user, and the plan-time checks on its settings. |
| `storage.tf` | The private photo bucket and the web service's and the jobs' role on it. |
| `secrets.tf` | The ten secrets (`SECRET_KEY`, the database password, the Microsoft sign-in certificate, the SMTP password, and the six of the Telegram bot: the gateway secret, its previous value, the webhook secret, its previous value, the Telegram login client secret and the bot token), which workload is given which (the web service's list follows `telegram_webhook_enabled`), and who may read them. |
| `service_accounts.tf`, `iam.tf` | The web service's account (`NAME-run`), the jobs' account (`NAME-jobs`) and the scheduler account, the deployer account, and the deployer's roles. |
| `workload_identity.tf` | The Workload Identity pool and the GitHub Actions provider, with the attribute condition. |
| `cloud_run.tf` | The web service, the `migrate` job and the `worker` job, the settings they are given, and the public-access grant. |
| `scheduler.tf` | The Cloud Scheduler job that starts the worker job (every minute by default; every 15 minutes with `worker_on_demand`), and, with `worker_on_demand`, the web service's account's right to start it too. |
| `domain.tf` | An optional custom-domain mapping (off by default). |
| `monitoring.tf` | Optional, on once `alert_email` is set: an email channel, an uptime check on `/api/health`, and alerts for the site not answering, a failed worker run and an email that failed for good. |
| `settings.tf` | The settings that are fixed (formerly inputs nobody set), as locals with a comment each (see "Fixed settings" under Inputs). |
| `locals.tf` | The addresses, `ALLOWED_HOSTS` and the sizing arithmetic that the checks use. |
| `outputs.tf` | The values to paste into GitHub, the Microsoft redirect URI and the rest (below). |
| `tests/` | `terraform test` files that plan the module against mock providers. |

There is no VPC, no VPC connector and no private IP. The database has a public address with **no authorised
networks**, so the only way to reach it is a Cloud SQL connector: Cloud Run's built-in one, or the Cloud SQL Auth
Proxy for an operator. Both need `roles/cloudsql.client` and both encrypt and verify the connection. That is
less to run and pay for than a private network, and no more open: nothing on the internet can open a
connection to the instance.

## Before you start

1. **A project with billing on.** Use one that holds only this application, which is what the project-level
   `roles/cloudsql.client` grant assumes (Cloud SQL has no per-instance policy to put it on).
2. **Terraform 1.9 or newer** (the module is checked with the version pinned in `.github/ci-tools/Dockerfile`), and `gcloud` signed in as someone who may
   create all of this. On a project of its own, Owner is the usual shortcut. Otherwise that person needs, at
   least, administrator roles for Service Usage, Cloud Run, Cloud SQL, Secret Manager, Cloud Storage, Artifact
   Registry, Cloud Scheduler and Service Accounts, plus `roles/iam.workloadIdentityPoolAdmin` and
   `roles/resourcemanager.projectIamAdmin` (the module sets IAM on the project, on service accounts and on the
   resources). A custom domain mapping also needs the domain verified for that person in Search Console.
3. **Application default credentials** for Terraform: `gcloud auth application-default login`.

### Bootstrap

Two things cannot be made by this module because it needs them first. Do both once, by hand.

```sh
# 1. The APIs Terraform itself uses to enable the others and to read the project
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com \
  iam.googleapis.com --project PROJECT_ID

# 2. A bucket for the Terraform state. Private, and versioned so an old state can be recovered.
gcloud storage buckets create gs://PROJECT_ID-tfstate --project PROJECT_ID --location REGION \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://PROJECT_ID-tfstate --versioning
```

**The state holds secrets.** The generated `SECRET_KEY` and database password are in it in plain text (as
`random_password` results and as the secret versions' data), so the state bucket must be private, versioned and
readable only by the people who run Terraform. Do not put it in the photo bucket, and do not widen it.

### Initialise

The backend is `gcs` with its settings left out of the code, so no project name is committed:

```sh
cd deploy/gcp/terraform
terraform init -backend-config="bucket=PROJECT_ID-tfstate" -backend-config="prefix=logistics-tracker"
```

To keep those two lines out of your shell history, put them in `backend.hcl` (git ignores it) and use
`terraform init -backend-config=backend.hcl`. Then copy `terraform.tfvars.example` to `terraform.tfvars`
(git ignores that too) and fill in `project_id`, `github_repository` and `smtp_host`.

## First apply

(The order of the whole first deployment, including Microsoft and the first deploy, is in
[`../README.md`](../README.md), section 1; these are the Terraform steps in it.)

1. `terraform plan`, then `terraform apply`. Expect the first apply to take a while: creating the Cloud SQL
   instance alone takes several minutes. There is a deliberate 60-second pause after the web and jobs accounts'
   grants, because Cloud Run may refuse to create a revision that references a secret in the seconds before
   the grant is visible to it.
2. The service, the migrate job and the worker job are created running Google's placeholder "hello" image
   (`placeholder_image`). The service passes its startup probe with it (that image answers 200 on every path),
   so the apply succeeds and the service URL shows Google's placeholder page until the pipeline's first deploy
   replaces it. **The worker job cannot run that image**, so Cloud Scheduler starts it every minute and every
   execution fails until then. That is expected and harmless. To avoid the noise set
   `worker_schedule_enabled = false` for the first apply and back to `true` after the first deploy (the default
   is `true` because forgetting to turn it back on would mean no email is ever sent).
3. `terraform output -raw github_repository_variables` prints the repository variables for the Deploy workflow,
   one `NAME=value` per line, in one block. Paste them into the repository's Settings, Secrets and variables,
   Actions, Variables (or save them to a file and run `gh variable set --env-file FILE`). They are variables,
   not secrets: none is a credential.
4. Register the Microsoft redirect URI (`terraform output microsoft_redirect_uri`) on the Entra app
   registration, put the sign-in certificate's key into Secret Manager and upload the certificate to the
   registration (below).
5. Put the tenant and client IDs in `terraform.tfvars` (`microsoft_tenant_id`, `microsoft_client_id`,
   `email_from_address`, `smtp_username`, `initial_admin_email`), put the SMTP password in its secret the same
   way, set `microsoft_certificate_placeholder = false` and `smtp_secret_placeholder = false` (the real values now
   exist) and apply again. `initial_admin_email` must be set before the first deploy: the migrate job reads it.
6. Run the Deploy workflow.

### The Microsoft sign-in certificate

The application signs in to Microsoft with a certificate, never a client secret (a secret expires within two
years; a self-signed certificate made for 100 years outlives the deployment, and Entra refuses 31 Dec 9999). The operator makes the key pair,
so Terraform creates only the empty container and the real value is added by hand: one PEM text with the
unencrypted private key and its certificate. It never enters Terraform's variables or state, or this repository.
The certificate alone is uploaded to the app registration.

```sh
gcloud secrets versions add logistics-tracker-microsoft-client-certificate \
  --data-file=ms-client-certificate.pem --project PROJECT_ID
```

(`terraform output secret_ids` prints the name; `deploy/gcp/README.md`, section 1.4, has the `openssl` command
that makes the file. Delete the file afterwards.) A value the application cannot use leaves Microsoft sign-in off
with a warning in the log, so the placeholder below is harmless. Cloud Run refuses to start a
revision whose secret has no versions, so Terraform also stores a **placeholder** as version 1 (`microsoft_certificate_placeholder = true`, the default). It is not a credential. Once
the real value is added as version 2, set `microsoft_certificate_placeholder = false` and apply, so that Terraform
removes the placeholder and can never put it back as the newest version. **Do not set it to false before the
real value exists**: the secret would have no version and new instances would not start.

### The Telegram secrets

The Telegram bot has six secrets, all empty containers filled by hand, so none of their values is ever in
Terraform's variables or state: the gateway secret (`NAME-telegram-gateway-secret`, web service), the previous
gateway secret kept during a rotation (`NAME-telegram-gateway-secret-previous`, web service), the webhook secret
(`NAME-telegram-webhook-secret`) and its previous value (`NAME-telegram-webhook-secret-previous`), which **the web
service is given only with `telegram_webhook_enabled`**, the Telegram login client secret
(`NAME-telegram-oidc-client-secret`, web service) and the bot token (`NAME-telegram-bot-token`: **the worker job
always, and the web service only with `telegram_webhook_enabled`**). That variable is the whole difference between
the two ways of hosting the bot: with it false (the default, the Telegram Serverless set-up) the web service holds
neither webhook secret nor the bot token; with it true it holds exactly those three more, because Telegram then
posts the updates to the site and the site itself sends the replies. No job ever holds a webhook secret, and
Terraform does not register the webhook with Telegram (that is `python manage.py telegram_webhook set`, run on the
operator's side). Each of the six holds a public **placeholder** as version 1 (`telegram_secret_placeholder`, one
switch), which the application reads as "not set". The placeholder differs from the Microsoft and SMTP ones in one
way: turning the switch off abandons the version instead of deleting it, so it can be turned off at any time without
leaving a secret with no version (the previous secrets, the webhook ones while the bot runs on Serverless, and the
login client secret often never hold anything else). The addresses to give @BotFather, the bot and Telegram are the
outputs `telegram_login_redirect_uri`, `telegram_gateway_url` and `telegram_webhook_url`; `../README.md`, sections 16
(Serverless) and 17 (the webhook), have the whole set-up and the rotation steps.

## Inputs

Only `project_id`, `github_repository` and `smtp_host` are required. `variables.tf` is the authority: each variable has a
full description and a validation that says what is accepted, and this table is only the first sentence of each. A
test (`backend/apps/core/tests/test_terraform_inputs_documented.py`) fails when a variable is missing from these tables
or from `terraform.tfvars.example`, or when either names one that does not exist.

### Fixed settings

The rest of what used to be inputs is **fixed** in [`settings.tf`](settings.tf), as locals with a comment each: the
Artifact Registry cleanup (the newest 5 image versions are kept, untagged ones go after 7 days, anything after 90),
the Cloud SQL edition, availability, disk, backups (daily from 18:00 UTC, 14 kept, 7 days of point-in-time
recovery, a final backup kept 30 days), maintenance window, TLS and connector settings, the database and user names,
the photo bucket's location and noncurrent-version retention, the web service's CPU, request timeout (300 s),
execution environment, probe paths and candidate tag, the jobs' size and timeouts, the Scheduler's region, the
deploying branch (`main`), the Workload Identity provider's ID, the SMTP port, the sender's display name and the labels.
They were variables that nobody set, and a value nobody sets is a way for the documents and the tests to disagree with
the deployment. **To change one, edit the value in `settings.tf` and apply** (read the plan first: changing one that
Cloud SQL or Cloud Run cannot change in place shows as a replacement). Nothing in a variable file can set them, and a
line naming one in an existing `terraform.tfvars` is ignored with a warning (`Value for undeclared variable`): delete it.

### Basics

| Variable | Type | Default | What it is |
|---|---|---|---|
| `project_id` | `string` | **required** | The Google Cloud project ID (not the number or the display name) that holds everything. |
| `region` | `string` | `"asia-southeast1"` | The region for Cloud Run, Cloud SQL, Cloud Storage, Artifact Registry and Secret Manager (for example "asia-southeast1"). |
| `name` | `string` | `"logistics-tracker"` | The base name of everything created: the Cloud Run service is called exactly this, the jobs "NAME-migrate" and "NAME-worker", the Cloud SQL instance "NAME-db" (unless `database_instance_name` is set), the service accounts "NAME-run", "NAME-deploy" and "NAME-sched". At most 20 characters, so that every service account ID fits Google's 30. |

### Cloud SQL

| Variable | Type | Default | What it is |
|---|---|---|---|
| `database_tier` | `string` | `"db-f1-micro"` | The Cloud SQL machine type. The default is the cheapest, shared-core, with 25 connections: `max_instances`, `gunicorn_workers` and `gunicorn_threads` are sized for it. |
| `database_instance_name` | `string` | `null` (`"NAME-db"`) | The name of the Cloud SQL instance, when it should not be `NAME-db`. It is part of the connection name, so changing it later replaces the instance; and Cloud SQL does not free a deleted instance's name for about a week. |
| `deletion_protection` | `bool` | `true` | Refuse to delete the Cloud SQL instance and the Cloud Run service and jobs: Terraform will not destroy them, and Cloud SQL itself refuses a deletion from the console, gcloud or the API. To tear down, set this to false and apply, then destroy (README.md, "Teardown"). |

### Photo bucket and secrets

| Variable | Type | Default | What it is |
|---|---|---|---|
| `photo_bucket_name` | `string` | `null` | The name of the photo bucket. |
| `smtp_secret_placeholder` | `bool` | `true` | The same for the SMTP password secret (`NAME-smtp-password`): a placeholder first version so Cloud Run can start; add the real value, then set this to false (refused without `smtp_username`). |
| `microsoft_certificate_placeholder` | `bool` | `true` | Put a placeholder in the first version of the Microsoft sign-in certificate, so that Cloud Run can start before you have added the real value (a revision cannot reference a secret that has no versions). |
| `telegram_secret_placeholder` | `bool` | `true` | The same for the six Telegram secrets (`NAME-telegram-gateway-secret`, `NAME-telegram-gateway-secret-previous`, `NAME-telegram-webhook-secret`, `NAME-telegram-webhook-secret-previous`, `NAME-telegram-oidc-client-secret`, `NAME-telegram-bot-token`), with **one** switch. Unlike the two above, turning it off never deletes a version (the placeholders are abandoned, so Terraform just stops managing them), because some of the six legitimately never get a real value: it is safe to set to false at any time. |

### Cloud Run service

| Variable | Type | Default | What it is |
|---|---|---|---|
| `allow_public_access` | `bool` | `true` | Let anyone on the internet reach the service (roles/run.invoker for allUsers). |
| `min_instances` | `number` | `0` | Instances kept running when there is no traffic. |
| `max_instances` | `number` | `3` | The most instances Cloud Run will start for each revision (a release runs two revisions at once, and the database budget counts both). |
| `gunicorn_workers` | `number` | `1` | Worker processes in each instance (WEB_CONCURRENCY). |
| `gunicorn_threads` | `number` | `2` | Threads in each worker (GUNICORN_THREADS). |
| `database_pool_size` | `number` | `0` | The most database connections each gunicorn worker may hold (DB_POOL_MAX_SIZE, web service only), through a pool its threads share, so that a small tier can serve more threads than it has connections. 0 means no pool: a connection for each thread, as before. |
| `memory` | `string` | `"2Gi"` | Memory for each web instance, for example "2Gi" or "1536Mi". 2Gi is recommended and 1Gi (what two workers' worst-case photo decoding just fits) is the least: the plan fails below what gunicorn_workers need. |

### Public address

| Variable | Type | Default | What it is |
|---|---|---|---|
| `public_base_url` | `string` | `null` | The address people type, with https:// and no path or trailing slash (PUBLIC_BASE_URL). |
| `custom_domain` | `string` | `null` | A domain name to serve the site on, for example "logistics.example.edu.sg", as the public address (unless public_base_url is set). |
| `create_domain_mapping` | `bool` | `false` | Create a Cloud Run domain mapping for custom_domain. |

### Application settings (plain environment variables)

| Variable | Type | Default | What it is |
|---|---|---|---|
| `microsoft_tenant_id` | `string` | `""` | The Entra directory (tenant) ID (MS_TENANT_ID). Your own directory, never `common`, `organizations` or `consumers`: a plan refuses those, because the application would not start with them. Blank is allowed until the app registration exists. |
| `microsoft_extra_tenant_ids` | `list(string)` | `[]` | Other Entra directories whose accounts may also sign in (MS_EXTRA_TENANT_IDS), by tenant ID only. With any listed, sign-in uses the `organizations` endpoint and a token must come from `microsoft_tenant_id` (which must then be an ID) or one of these; set the app registration to "Multiple Entra ID tenants", allowing only these. Their accounts are matched to invitations by sign-in name only. |
| `microsoft_client_id` | `string` | `""` | The Entra app registration's application (client) ID (MS_CLIENT_ID). |
| `smtp_host` | `string` | **required** | The SMTP server (SMTP_HOST). All email goes through SMTP (`EMAIL_TRANSPORT=smtp` is fixed in `cloud_run.tf`; the Microsoft Graph transport and its `email_transport` input were removed on 15 Dec 2026). For Amazon SES: `email-smtp.REGION.amazonaws.com`, in the region where the sender is verified. |
| `smtp_username` | `string` | `""` | The SMTP user name (SMTP_USER), not a secret. For Amazon SES: the access key ID of the IAM user made for sending. The password is the secret `NAME-smtp-password`. Email does **not** stay off while this is blank or the secret holds its placeholder: the server refuses each message, and after six attempts it is marked failed for good (only a manual retry sends it). Fill both before anyone can use the application. `smtp_secret_placeholder = false` is refused without it. |
| `email_from_address` | `string` | `""` | The sender address (EMAIL_FROM_ADDRESS): an address the SMTP service may send as (Amazon SES: one on a verified domain or a verified address). |
| `email_links` | `bool` | `true` | Link to the site in emails (EMAIL_LINKS). False writes the address out as text instead of linking it: the stopgap while a new address sends mail with links to it into junk (`deploy/gcp/README.md`, "Sending email"). |
| `initial_admin_email` | `string` | `""` | The email address invited as the first administrator when the migrate job finds no administrator (INITIAL_ADMIN_EMAIL). |
| `enable_django_admin` | `bool` | `false` | Serve the Django admin at /django-admin/ (ENABLE_ADMIN): the break-glass way in, to be switched on only while it is needed (`deploy/gcp/README.md`, "If nobody can sign in"). |
| `mcp_enabled` | `bool` | `true` | Serve the AI assistant endpoint at /api/mcp (MCP_ENABLED). |
| `mcp_rate_limit_per_minute` | `number` | `120` | Requests per person per minute at /api/mcp, all of a person's access keys together (MCP_RATE_LIMIT_PER_MINUTE); 0 turns the limit off. Counted in the database and shared by every instance, in a fixed one-minute window (a burst of up to twice the figure is possible across a boundary). |
| `alert_email` | `string` | `""` | Where alerts go. Blank creates no monitoring. Set it **after the first deploy has worked**: before that the placeholder worker image fails every scheduled run, and a custom domain may not have its certificate yet. |
| `uptime_check_host` | `string` | `null` | The host the uptime check asks. Null is the public address. Set it to the run.app host while a custom domain's certificate is still being issued, then back to null. |

### Telegram bot

The bot is off until `telegram_enabled` is true. The first four are plain settings (none is a secret) given to the web
service and both jobs; the fifth, `telegram_webhook_enabled`, is not a setting of the application at all: it decides
which of the bot's secrets the web service is given. The six secrets are Secret Manager containers filled by hand
(`telegram_secret_placeholder`, above), and `../README.md`, sections 16 (the bot on Telegram Serverless) and 17 (the
bot as a webhook to the site), have the order of the set-up.

| Variable | Type | Default | What it is |
|---|---|---|---|
| `telegram_enabled` | `bool` | `false` | The bot's master switch (TELEGRAM_ENABLED). False answers `404` at the gateway and to Telegram login and queues and sends nothing to Telegram; linked accounts stay linked. Needs `telegram_bot_username`. |
| `telegram_bot_username` | `string` | `""` | The bot's username from @BotFather, without the `@` (TELEGRAM_BOT_USERNAME): 5 to 32 letters, digits or underscores, starting with a letter and ending in `bot`, the rule `backend/config/settings.py` enforces at start-up (a plan refuses what it would refuse). |
| `telegram_oidc_client_id` | `string` | `""` | The Client ID @BotFather shows under Login Widget (TELEGRAM_OIDC_CLIENT_ID): digits. Its Client Secret is the secret `NAME-telegram-oidc-client-secret`. Blank leaves "Log in with Telegram" off (the code ways of linking stay). |
| `telegram_rate_limit_per_minute` | `number` | `30` | Updates one Telegram account may send the gateway a minute (TELEGRAM_RATE_LIMIT_PER_MINUTE); 0 turns the limit off. Counted in the database and shared by every instance, in a fixed one-minute window. |
| `telegram_webhook_enabled` | `bool` | `false` | Host the bot as a webhook straight to the site (Telegram posts to `POST /api/telegram/webhook`, the site sends the replies) instead of on Telegram Serverless. **The price: the web service is then given the bot token** as well as `TELEGRAM_WEBHOOK_SECRET` and `TELEGRAM_WEBHOOK_SECRET_PREVIOUS`; false gives it none of the three and changes nothing else. Needs `telegram_enabled = true` (a plan refuses it otherwise), which stays what turns the bot on. It does not register the webhook (`python manage.py telegram_webhook set` does, on the operator's side), and a bot has one webhook at a time. `../README.md`, section 17. |

### Jobs and the worker schedule

| Variable | Type | Default | What it is |
|---|---|---|---|
| `worker_schedule` | `string` | `"* * * * *"` | How often Cloud Scheduler starts a worker pass, in cron format. |
| `worker_schedule_enabled` | `bool` | `true` | Whether Cloud Scheduler is running the worker job. |
| `worker_on_demand` | `bool` | `false` | Start the worker job as soon as the application queues an email (WORKER_TRIGGER_JOB), so mail leaves in seconds; grants the web service's account `roles/run.invoker` on the worker job only. The scheduled pass stays as the safety net (retries, the hourly reminders, the weekly digest), so `worker_schedule` can then be slow, for example `*/15 * * * *`. |

### GitHub Actions

| Variable | Type | Default | What it is |
|---|---|---|---|
| `github_repository` | `string` | **required** | The GitHub repository whose Actions workflows may deploy, as OWNER/NAME, spelt exactly as GitHub spells it (case matters: it is compared with the repository claim in the workflow's token). |
| `github_repository_id` | `string` | `null` | The repository's numeric ID (`gh api repos/OWNER/NAME --jq .id`). Strongly recommended, not required: a plan warns while it is null (a name can be reused, an ID cannot). |
| `github_environment` | `string` | `"production"` | Only jobs that declare this GitHub environment (`environment: production` in the workflow) may deploy. |
| `workload_identity_pool_id` | `string` | `"github"` | The ID of the Workload Identity pool: 4 to 32 lower-case letters, digits and hyphens, starting and ending with a letter or digit, and **not starting with `gcp-`** (Google reserves that prefix; a plan refuses it). Pool IDs are unique across a project, so a second deployment in the same project needs its own; that is why this one is a variable and the provider's ID (`github-actions`) is not. |

## Outputs

| Output | What it is |
|---|---|
| `github_repository_variables` | The block to paste into the repository's Actions variables: `GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT`, `GCP_ARTIFACT_REPOSITORY`, `GCP_SERVICE`, `GCP_MIGRATE_JOB`, `GCP_WORKER_JOB` and `GCP_CANDIDATE_TAG`. Print it with `terraform output -raw github_repository_variables`. |
| `microsoft_redirect_uri` | `PUBLIC_BASE_URL/api/auth/microsoft/callback`: register it on the Entra app registration. |
| `telegram_login_redirect_uri` | `PUBLIC_BASE_URL/api/auth/telegram/callback`: register it as the Allowed URL under Login Widget in @BotFather (only needed for "Log in with Telegram"). |
| `telegram_gateway_url` | `PUBLIC_BASE_URL/api/telegram/gateway`: the address the Telegram Serverless bot posts updates to; it is given to the bot's configure task (`telegram-bot/README.md`). Not a secret. |
| `telegram_webhook_url` | `PUBLIC_BASE_URL/api/telegram/webhook`: the address Telegram posts updates to when the bot is a webhook to the site (`telegram_webhook_enabled`). `python manage.py telegram_webhook set` registers it, run on the operator's side and not as a Cloud Run job (`../README.md`, section 17). Not a secret. |
| `service_url`, `public_base_url`, `allowed_hosts` | Cloud Run's address for the service, the address the application is told is its own, and the host names it accepts. |
| `artifact_registry_path` | `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY`: where images are pushed (append `/IMAGE:TAG`). |
| `runtime_service_account`, `jobs_service_account`, `deployer_service_account`, `scheduler_service_account` | The four accounts: the web service's, the jobs', the pipeline's and the scheduler's. |
| `workload_identity_provider`, `workload_identity_attribute_condition` | The provider's full name, and the condition a token must satisfy (read it once and check it says what you expect). |
| `database_instance_connection_name`, `database_name`, `database_user`, `database_max_connections` | For the Cloud SQL Auth Proxy, and the connection budget as the plan checked it. |
| `photo_bucket` | The bucket's name. |
| `secret_ids` | The ten Secret Manager secret names, by what they hold. |
| `worker_schedule` | The Scheduler job's name, region, cron, whether it is running, and whether the web service also starts the worker itself (`on_demand`). |
| `dns_records` | The records to create for a custom domain mapping (empty unless `create_domain_mapping`). |

`GCP_ARTIFACT_REPOSITORY` is the repository's **ID** (`logistics-tracker`), not a path: the pipeline builds the
image path from `GCP_REGION`, `GCP_PROJECT_ID` and it, as `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/IMAGE`.
`GCP_CANDIDATE_TAG` is the Cloud Run traffic tag the pipeline must give the new revision for its smoke test
(`candidate`, fixed in `settings.tf`): the tag's address is in `ALLOWED_HOSTS`, and Django answers any other host name with `400`.

## Who may do what

Four service accounts, none with an owner, editor or admin role. Every role is granted on the resource it
protects where Google allows that, not on the project. The web service and the two jobs run as **different**
accounts, so that each can read only the secrets it uses: the web service (the one workload the internet can
reach) never sends mail, so it cannot read the SMTP password, and, unless `telegram_webhook_enabled` is true, it
sends no Telegram message either, so it cannot read the Telegram bot token or a webhook secret (with the webhook on
the site sends the bot's replies itself, and it is given those three: the price of that way of hosting the bot).
The jobs never sign anyone in or answer the Telegram bot, so they cannot read the Microsoft sign-in certificate or
the Telegram gateway, webhook and login secrets, in either mode. (`secrets.tf` says why each workload needs what it
does.)

| Principal | Role | On | Why |
|---|---|---|---|
| Web service (`NAME-run`) | `roles/cloudsql.client` | The project | Connect to Cloud SQL through the connector. Cloud SQL instances have no IAM policy of their own, so this is project-wide: it is why the project should hold only this application. |
| | `roles/secretmanager.secretAccessor` | Six secrets: `SECRET_KEY`, `DB_PASSWORD`, `MS_CLIENT_CERTIFICATE`, `TELEGRAM_GATEWAY_SECRET`, `TELEGRAM_GATEWAY_SECRET_PREVIOUS`, `TELEGRAM_OIDC_CLIENT_SECRET`; **nine with `telegram_webhook_enabled`**, which adds `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_WEBHOOK_SECRET_PREVIOUS` and `TELEGRAM_BOT_TOKEN` | Read the secrets Cloud Run passes the service as environment variables. Never the SMTP password. By default not the Telegram bot token either: the service queues Telegram messages and never sends them. The gateway secret and the webhook secret are the proof that an update came from Telegram, so only the workload that answers the bot holds them. With the webhook on the site answers Telegram itself, which is why the web service then holds the webhook secrets and the bot token. Cloud Run checks this when a revision is created and when an instance starts. |
| | `roles/storage.objectUser` | The photo bucket | Read, write, list and delete photo objects. No bucket settings, no IAM, no object ACLs, no other bucket. |
| Jobs (`NAME-jobs`) | `roles/cloudsql.client` | The project | The same, for the `migrate` and `worker` jobs. |
| | `roles/secretmanager.secretAccessor` | Four secrets: `SECRET_KEY`, `DB_PASSWORD`, `SMTP_PASSWORD`, `TELEGRAM_BOT_TOKEN` | The worker job sends the mail and the Telegram notifications and both jobs use the database (the bot token is the worker's in both modes). Not the Microsoft sign-in certificate or the gateway, webhook and Telegram login secrets: nothing a job does signs anyone in or answers the bot. (The `migrate` job is given only the first two as variables but, running as the same account, could read the other two through the API: it is not reachable from the internet, and a third account for it would buy little.) |
| | `roles/storage.objectUser` | The photo bucket | One-off management commands are executions of the worker job, and `prune_item_images` lists and deletes photo files. The scheduled worker pass never touches a photo. |
| Deployer (`NAME-deploy`) | `roles/iam.workloadIdentityUser` | The deployer account itself | Lets GitHub, and only a workflow of `github_repository`, become this account. This is the only way in: it has no key. |
| | `roles/run.developer` | The service, the migrate job and the worker job | Create and update revisions, move traffic and tags, update and run the jobs. It cannot change who may call the service (no `setIamPolicy`), so the pipeline cannot make the service public or private, or grant itself anything. |
| | `roles/artifactregistry.writer` | The repository | Push the image. |
| | `roles/iam.serviceAccountUser` | The web service's account, and the jobs' account (one binding each) | A revision or an execution runs as one of them, and Cloud Run only lets an identity deploy one that may act as it. The only accounts it may act as (not the scheduler's). |
| Scheduler (`NAME-sched`) | `roles/run.invoker` | The worker job | Run the worker job (`run.jobs.run`). It cannot start the migrate job, read anything or change anything. |
| Web service (`NAME-run`), only with `worker_on_demand` | `roles/run.invoker` | The worker job | The web service starts the worker as soon as it queues an email (the same call the Scheduler makes). It cannot override the job's arguments or start the migrate job. |
| Anyone (`allUsers`) | `roles/run.invoker` | The service | Reach the web application (when `allow_public_access` is true, the default). The application signs people in itself. |
| GitHub (federated) | Impersonate the deployer | Via the Workload Identity provider | Only a token that passes the provider's attribute condition (below) gets anything. |

Not granted to the deployer, on purpose: any Secret Manager role (it never reads or sets a secret), any Cloud
SQL, Cloud Storage or Scheduler role, `roles/run.admin` (its extra permission is exactly `setIamPolicy`), and
`roles/serviceusage.serviceUsageConsumer` (only a deploy straight from source needs it; this pipeline pushes an
image it has already built). Cloud Run's own service agent pulls the image from Artifact Registry (it has that
access to repositories in the same project automatically), and Cloud Scheduler's service agent is created by
Google when the API is enabled and needs no role: the call is made as the scheduler account.

### What a GitHub workflow must satisfy

Google checks the attribute condition on GitHub's signed token before any account is involved:

- the repository is exactly `github_repository` (case counts);
- the run is on the `main` branch (`github_branch` in `settings.tf`): the token's `ref` is `refs/heads/main`, so a
  pull request, another branch and a tag are all refused;
- the job declares the environment `github_environment` (default `production`): the deploy job must say
  `environment: production`, and (as with any workflow using OIDC) `permissions: id-token: write`;
- and, if you set `github_repository_id`, the repository's numeric ID matches, which stops a different
  repository that someone later creates under the same name. **Set it:** without it, a repository that reuses the
  name (after a rename or a deletion of the real one) that pushes to its own `main` and names the `production`
  environment (GitHub creates one on first use) satisfies every part of the condition and can act as the deploy
  account, and so run any image as the application. It stays optional so that the bootstrap does not depend on
  the repository existing; `terraform plan` warns (`check "workload_identity_pins_the_repository_id"`) on every
  plan until it is set. The condition does not pin the workflow file either: any workflow that reaches `main`
  can use the environment, which is what branch protection and the environment's required reviewers guard.

All parts that are set must hold. The branch rule cannot be dropped; setting `github_environment` to `null` drops the
environment rule. The environment rule is what lets GitHub's own protections (required reviewers, a
deployment-branch rule) be enforced by Google as well: a workflow cannot reach Google while skipping them.
`terraform output workload_identity_attribute_condition` prints the exact condition. Each claim the condition
reads is also mapped to a provider attribute (`attribute.repository`, `attribute.ref`, and `attribute.environment`
or `attribute.repository_id` when those rules are on), because Google's deployment-pipeline guidance says every
field of a condition must have an attribute mapping, although its main reference says a condition may read the raw
`assertion` without one. Mapping them removes the doubt; a claim the condition does not use is left unmapped, so
that a missing claim cannot refuse a token on its own.

## Database

Cloud SQL for PostgreSQL 18, **Enterprise edition** (the default for PostgreSQL 16 and later is Enterprise Plus,
which takes only the `db-perf-optimized-*` tiers and costs several times more, so the module asks for Enterprise
explicitly). One zone, an SSD that starts at 10 GB and grows by itself to 50, automated daily backups (14 kept),
point-in-time recovery (7 days of log), a weekly maintenance window (Sundays 19:00 UTC, which is Monday 03:00 in Singapore), TLS required,
deletion protection on both in Terraform and in Cloud SQL itself, and a final backup kept for 30 days if the
instance is deleted.

**The default tier, `db-f1-micro`, is a shared-core machine** (0.6 GB, 25 connections) that Google describes as
designed "to provide low-cost test and development instances only", and it is not covered by the Cloud SQL SLA.
`terraform plan` prints a warning saying so. It is the cheapest tier and is enough for a handful of people using
it at once, but for a site people depend on use `db-custom-1-3840` (one dedicated vCPU, 3.75 GB) or larger. Its
25 connections are why the service defaults to 1 worker x 2 threads and 3 instances (see below), and moving to a
bigger tier is a one-line change (`database_tier`) that raises the room for instances.

### Database connections

Unless there is a pool (`database_pool_size`, below), every request thread holds a database connection, and
PostgreSQL's `max_connections` depends on the tier's memory: 25 for `db-f1-micro`, 50 for `db-g1-small`, 100 from
3.75 GB, 200 from 6 GB, 400 from 7.5 GB, then more. The service can hold at most `max_instances x workers x
threads` connections **for each revision that is running**, the jobs 2 and PostgreSQL and Cloud SQL's own tools
some, so the plan refuses a service where

    2 (revisions) x max_instances x gunicorn_workers x C + 2 (jobs) + 10 (headroom) > max_connections

with `C`, the connections one worker can hold, equal to `gunicorn_threads` (no pool, the default) or to
`min(database_pool_size, gunicorn_threads)` (a pool).

**The pool.** With `database_pool_size` above 0 the web service is given `DB_POOL_MAX_SIZE`, and each gunicorn
worker process has one pool of at most that many connections, shared by its threads: a request borrows a connection
when it first needs one and gives it back when it ends, so a thread that serves a page of the single-page app, a
probe or (once its view is done) a photo uses none. The budget counts the pool's **maximum**, never what it holds
on average, because the pool can only be relied on to grow: its background threads run when Cloud Run gives the
instance CPU, which is while it serves a request, so an idle instance may keep every connection it opened. A pool
equal to the threads changes no connection count (and no thread can wait for a connection); a smaller one is what
lets a small tier run more threads. A request that finds every connection busy waits up to 10 seconds and is then
answered `503` with `Retry-After`. The web service only: the `migrate` and `worker` jobs are one short process each
and never get the variable. `deploy/gcp/README.md`, "Sizing", works the smallest tier through, and nothing about the
pool has been tried on Cloud Run or Cloud SQL.

Cloud Run's `max_instance_count` applies **per revision**, and a release always runs two: the pipeline stages the
new revision beside the one that serves, moves traffic, and the old revision's instances stay up until Cloud Run
retires them, which can take many minutes (a rollback does the same the other way round). They keep their
connections for that time, because Django closes a connection only when a request starts or ends on its thread (and
a pool, above, can only be relied on to give connections back while the instance has CPU), so an instance that no
longer gets requests still holds everything it opened. Under steady load both revisions can
be full at once; counting only one would let the new instances fail with `too many connections` during the deploy
window, while the plan passed.

| Tier | max_connections | Most instances at 1 worker x 2 threads (the default) | at 2 x 4 (the image's own) | at 1 x 8 with a pool of 2 |
|---|---|---|---|---|
| `db-f1-micro` | 25 | 3 | none | 3 |
| `db-g1-small` | 50 | 9 | 2 | 9 |
| `db-custom-1-3840` | 100 | 22 | 5 | 22 |

(Each Cloud Run instance may also hold at most 100 connections to one Cloud SQL instance.) If
`database_flags` (a local in `settings.tf`, empty) sets `max_connections`, that value is used instead of the tier's
default. A tier whose memory the module cannot work out from its name (it knows the two shared-core tiers and
`db-custom-*`; the `db-perf-optimized-*` tiers need the ENTERPRISE_PLUS edition, which this module does not run) needs
the flag set, and the plan says so.

### Connector enforcement

`database_connector_enforcement = "REQUIRED"` (a local in `settings.tf`, `NOT_REQUIRED` as shipped) makes the instance refuse every connection that does not come
through a Cloud SQL connector. It is a second lock on a door that is already closed (there are no authorised
networks), and it is **not the default** because Google does not document that Cloud Run's built-in connection
works with it. After the first successful deploy, try it: set the local to `REQUIRED`, apply, and check that
`/api/health` still answers 200. If the service stops reaching the database, set it back.

### Cost

The things that cost money while nobody is using the site, so that none is a surprise: the Cloud SQL instance
(it runs all the time; this is nearly all of it), a Cloud Run `min_instances` above 0, the photo bucket's
storage (including the old versions it keeps, below) and the ten Secret Manager secrets. Cloud Scheduler's
single job is normally within its free allowance (three jobs per billing account). Cloud Run at `min_instances = 0` costs nothing idle, at the price of a
cold start of several seconds on the first request after a quiet spell. Use Google's pricing calculator for
figures: they change, and none is written here.

## Photos

The bucket is private in every way Cloud Storage can express (uniform bucket-level access, public access
prevention enforced, no CORS, no object ACLs), and the only account that can read or write it is the runtime
account. Browsers never see the bucket: the application serves each photo after checking the person's permission.

**Versioning is on**, so a file that the application deletes or overwrites is kept as a noncurrent version for
`photo_noncurrent_retention_days` (30, in `settings.tf`) and then erased by a lifecycle rule. Cloud Storage's own soft delete (7
days by default) comes on top. To bring a deleted photo back inside that window, an operator lists the noncurrent
versions (`gcloud storage ls --all-versions gs://BUCKET/items/ITEM_ID/`) and copies the one wanted back to its
live name (`gcloud storage cp gs://BUCKET/PATH#GENERATION gs://BUCKET/PATH`). The database row of a photo the
application deleted is gone, so a restored file reaches the application only if the row is restored too (from a
database backup); the file alone is an orphan that `prune_item_images` would remove.

## Rotating a secret

- **Microsoft sign-in certificate** (before its end date, or if it leaked or was lost): make a new one, upload its
  certificate to the app registration, add it as a new version with `gcloud secrets versions add` (above). It is
  picked up by each instance as it starts, so the running ones have to be replaced (below). Then remove the old
  certificate from the registration and disable the old version.
- **The Telegram secrets** are added by hand like the SMTP password and never enter Terraform: the gateway secret is
  rotated with an overlap through `NAME-telegram-gateway-secret-previous`, the webhook secret the same way through
  `NAME-telegram-webhook-secret-previous` (and then `telegram_webhook set` once more, so that Telegram sends the new
  value), the bot token and the login client secret by a new version after @BotFather has issued a new value. Each is
  picked up as an instance starts, so the running ones have to be replaced (below), the bot token's only for the web
  service and only with `telegram_webhook_enabled` (the worker job reads it at its next run). The steps, including
  what to do when one has leaked, are in `../README.md`, section 16, "Rotating the secrets", and section 17, "Rotating
  the webhook secret".
- **`SECRET_KEY`**: `terraform apply -replace=random_password.secret_key`, then replace the running instances
  (below). Everyone is signed out (Django's sessions are tied to the key); personal access keys are not
  affected (they are stored as hashes, not signed).
- **Database password**: `terraform apply -replace=random_password.database` changes the password on the Cloud SQL
  user and stores it as a new secret version in the same apply. Instances that are already running keep the old
  password and fail on new connections until they are replaced, so replace them straight after and expect a
  short burst of errors.

**Replacing the running instances is not something the Deploy workflow is certain to do.** Nothing in the service's
definition changes in a rotation (it reads `latest`), and the workflow's image tag is the commit's SHA, so run again
on the commit that is already live it asks for the same image with the same settings, and `gcloud run services
update` may create no new revision (it then smoke-tests and keeps the one that is serving). That has **not been
tried against a real project**. So after running the workflow, check that a revision created after the rotation
exists and has the traffic (`gcloud run revisions list --service NAME --region REGION --limit 3`; `gcloud run
services describe NAME --region REGION --format='yaml(status.traffic)'`). If there is none, push a commit that
changes a file the workflow does not ignore (anything but Markdown, `docs/`, `telegram-bot/` and `.github/dependabot.yml`), which
gives the next release a new image tag; do not rely on an empty commit, which changes no file. Waiting for scaling
works only when instances go away (`min_instances = 0` and a quiet hour), so it is not a plan for a database
password. `../README.md`, section 6, has the same steps.

Cloud Run reads `latest` when an instance starts. Google recommends pinning a version for environment variables
instead, so a bad new version cannot stop new instances from starting; the module uses `latest` because the
Microsoft secret is added by hand (Terraform does not know its version) and because it keeps rollbacks working
across a rotation. If you disable or destroy the newest version, new instances fail to start until a good one is
the newest.

## Custom domain

Set `custom_domain` to make the application treat a domain as its own address (it becomes `PUBLIC_BASE_URL` and
is added to `CSRF_TRUSTED_ORIGINS` and `ALLOWED_HOSTS`; the run.app address keeps working). That alone creates
nothing, which is right when a load balancer answers for the domain. To have Cloud Run answer for it, also set
`create_domain_mapping = true`, after verifying the domain for the account that runs Terraform. Then create the
DNS records in the `dns_records` output, and wait for the certificate (up to an hour).

Cloud Run documents domain mapping as a **preview** feature with limits: only some regions, extra latency, and no
Identity-Aware Proxy, Cloud CDN or load-balancer features. For a production site a global external Application
Load Balancer with a serverless network endpoint group in front of the service is the supported route; the module
does not build it. If you use one, set `public_base_url` to its address and register that on the Entra app
registration instead.

Changing the public address changes the Microsoft redirect URI: register the new one (`terraform output
microsoft_redirect_uri`) before people use it.

## Limits to know

- **The MCP rate limit is a backstop, not a quota.** `MCP_RATE_LIMIT_PER_MINUTE` is counted in the database,
  so every instance shares it and a restart does not reset it. It is a fixed one-minute window, so a burst of up
  to twice the figure is possible across a boundary.
- **Traffic is the pipeline's, not Terraform's.** The service ignores changes to its image and its traffic, so
  `terraform apply` never reverts a deploy or a rollback. The other side of that: a setting changed here (memory,
  an environment variable) creates a new revision that, because the pipeline has pinned traffic to a named
  revision, takes **no traffic** until the Deploy workflow next runs. After changing the service's settings,
  run the Deploy workflow. The pipeline must change nothing else on the service or the jobs (no `--memory`, no
  `--set-env-vars`): Terraform would revert it at its next apply.
- **A private service (`allow_public_access = false`) cannot be released to by the pipeline as shipped.** The
  smoke tests call the candidate's and the live address with no identity token, so Cloud Run answers `403` and
  the candidate never passes (traffic does not move, so nothing breaks). A plan warns about it
  (`check "the_pipeline_needs_a_public_service"`) and does not refuse it, because an organisation policy that
  restricts sharing to your own domain refuses the `allUsers` grant and `false` is the only way past it. Closing
  the gap means giving each smoke test an identity token (`smoke.sh` takes it in `SMOKE_HEADER`, ideally as
  `X-Serverless-Authorization`, which Cloud Run checks so that `Authorization` stays the application's) and giving
  the deploy account `roles/run.invoker` on the service. Cloud Run's documentation says the token's audience stays
  the service's URL even when the request goes to a tagged address. It was not built because the rest could not be
  tried here: `google-github-actions/auth` documents its ID tokens (`token_format: id_token`) as lasting at most
  ten minutes, which is shorter than a release can take, so each smoke test would need a token made when it runs,
  and how to make one from Workload Identity Federation credentials inside `release.sh` (the deploy account would
  have to be allowed to make tokens for itself) needs a real project to settle. A private service also has no
  way for people to reach it without Google sign-in unless something such as Identity-Aware Proxy or a load
  balancer is put in front, which this module does not build (`../README.md`, section 11).
- **A cold start takes several seconds** at `min_instances = 0`: Django starts and connects to the database
  (startup CPU boost is on). The startup probe allows two minutes.
- **Reused names.** Cloud SQL instance names cannot be reused for about a week after deletion, and Workload
  Identity pool and provider IDs not for 30 days (a deleted pool can be restored instead). Change `name` or the
  IDs, or wait, if you tear down and rebuild.

## Teardown

Deletion protection stops a casual `terraform destroy`, and the photo bucket cannot be destroyed while it holds
objects. To remove everything:

1. Set `deletion_protection = false` and apply (it unlocks the Cloud SQL instance, the service and the jobs).
2. Empty the photo bucket if you mean to lose the photos: `gcloud storage rm --recursive
   --all-versions gs://BUCKET/**`.
3. `terraform destroy`.

Cloud SQL keeps a final backup for `database_final_backup_retention_days` (30, in `settings.tf`) and the automated backups that
existed, so a deleted database can be restored into a new instance in that time. The APIs stay enabled, and the
state bucket is not part of the module: delete it by hand if the project is going too.

## Checks

```sh
# From the repository root. A function, not a variable: a command line kept in a variable is split at
# every space, which fails in a checkout whose path has one. MSYS_NO_PATHCONV=1 is for Git Bash on
# Windows (it stops `-w /w` becoming a Windows path) and is ignored elsewhere.
tf() { MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/deploy/gcp/terraform:/w" -w /w "$(sh .github/ci-tools/image.sh terraform)" "$@"; }
tf fmt -check -recursive
tf init -backend=false
tf validate
tf test
```

`terraform test` plans the module against **mock providers** (no credentials, nothing created) in `tests/`. It
checks that the defaults plan, that the addresses, `ALLOWED_HOSTS`, environment variables and the attribute
condition come out as documented, and that each safety check refuses what it is for: too many instances for the
database, too little memory for the workers, a tier that needs the ENTERPRISE_PLUS edition or whose connection limit
the module cannot tell, a malformed repository name, a pool ID that Google would refuse (`gcp-` prefix, wrong
length, a hyphen at either end), a multi-tenant Microsoft tenant, and so on, that the two warnings (a shared-core
database, no repository ID) fire, that each workload is given only its own secrets, and that the fixed settings of
`settings.tf` reach the resources (`defaults.tftest.hcl`: a change to one is a change to that test).
After changing a provider version, run `tf providers lock` for the
five platforms (`linux_amd64`, `linux_arm64`, `darwin_amd64`, `darwin_arm64`, `windows_amd64`) and commit
`.terraform.lock.hcl`.

## What has not been verified

None of this has met a real Google Cloud project. In particular:

- **No `terraform plan` or `apply`** against Google, so provider-side errors (a field Google rejects, an API
  not enabled, a quota, an organisation policy) are unknown. An organisation policy that restricts sharing to
  your own domain refuses the `allUsers` grant. `allow_public_access = false` gets past it, but the Deploy
  workflow as shipped then cannot smoke-test the candidate (Cloud Run answers it `403`, so nothing is ever
  released; a plan warns about it): it would need a Google identity token in the smoke tests' header, which no
  step makes today (see "Limits to know", and `../README.md`, section 11).
- **Cloud Run's real probe requests.** The probes carry no `Host` header because the application answers
  `/api/health` (startup) and `/api/live` (liveness) whatever `Host` it is sent. Cloud Run does not document which
  one its probes send. (Checked locally: both paths answer `200` for `169.254.8.129:8080` and `evil.example`,
  while `/` and every other path answer `400`, which is why the liveness probe does not ask for `/`.)
- **`connector_enforcement = REQUIRED`** with Cloud Run's built-in connection (above).
- **Whether `roles/run.developer`, granted on the service and the two jobs, is enough for every command the
  pipeline runs.** It is Google's documented role for deploying a container; the pipeline's first run is the test.
- **Whether a settings change applied by Terraform really lands as a new revision without traffic** once the
  pipeline has pinned traffic to a revision (as described under "Limits to know").
- **`final_backup_config` and point-in-time recovery on a shared-core tier**, and IAM propagation inside the
  60-second pause.
- **Workload Identity Federation with GitHub**, end to end: the attribute condition is built from the documented
  claims, and the tokens it must accept are the ones `google-github-actions/auth` receives.
- **`terraform destroy`** and the teardown steps above.
