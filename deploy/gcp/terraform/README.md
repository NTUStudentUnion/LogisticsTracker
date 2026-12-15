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
| `artifact_registry.tf` | The Docker repository for the application image, with cleanup policies (keep the newest 20 versions, delete untagged ones after 7 days and anything after 90). |
| `database.tf` | The Cloud SQL for PostgreSQL 18 instance, its database and user, and the plan-time checks on its settings. |
| `storage.tf` | The private photo bucket and the web service's and the jobs' role on it. |
| `secrets.tf` | The four secrets (`SECRET_KEY`, the database password, the Microsoft client secret, the SMTP password), which workload is given which, and who may read them. |
| `service_accounts.tf`, `iam.tf` | The web service's account (`NAME-run`), the jobs' account (`NAME-jobs`) and the scheduler account, the deployer account, and the deployer's roles. |
| `workload_identity.tf` | The Workload Identity pool and the GitHub Actions provider, with the attribute condition. |
| `cloud_run.tf` | The web service, the `migrate` job and the `worker` job, the settings they are given, and the public-access grant. |
| `scheduler.tf` | The Cloud Scheduler job that starts the worker job (every minute by default; every 15 minutes with `worker_on_demand`), and, with `worker_on_demand`, the web service's account's right to start it too. |
| `domain.tf` | An optional custom-domain mapping (off by default). |
| `monitoring.tf` | Optional, on once `alert_email` is set: an email channel, an uptime check on `/api/health`, and alerts for the site not answering, a failed worker run and an email that failed for good. |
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
   registration and put the client secret into Secret Manager (below).
5. Put the tenant and client IDs in `terraform.tfvars` (`microsoft_tenant_id`, `microsoft_client_id`,
   `email_from_address`, `smtp_username`, `initial_admin_email`), put the SMTP password in its secret the same
   way, set `microsoft_secret_placeholder = false` and `smtp_secret_placeholder = false` (the real values now
   exist) and apply again. `initial_admin_email` must be set before the first deploy: the migrate job reads it.
6. Run the Deploy workflow.

### The Microsoft client secret

The value comes from Microsoft, so Terraform creates only the empty container and the real value is added by
hand. It never enters Terraform's variables or state, or this repository.

```sh
printf '%s' 'THE-CLIENT-SECRET-VALUE' | gcloud secrets versions add logistics-tracker-microsoft-client-secret \
  --data-file=- --project PROJECT_ID
```

(`terraform output secret_ids` prints the name. The command puts the value in your shell history: write it to
a file and use `--data-file=FILE` instead if that matters, then delete the file.) Cloud Run refuses to start a
revision whose secret has no versions, so Terraform also stores a **placeholder** as version 1 (`microsoft_secret_placeholder = true`, the default). It is not a credential. Once
the real value is added as version 2, set `microsoft_secret_placeholder = false` and apply, so that Terraform
removes the placeholder and can never put it back as the newest version. **Do not set it to false before the
real value exists**: the secret would have no version and new instances would not start.

## Inputs

Only `project_id`, `github_repository` and `smtp_host` are required. `variables.tf` is the authority: each variable has a
full description and a validation that says what is accepted, and this table is only the first sentence of each.

### Basics and the image repository

| Variable | Type | Default | What it is |
|---|---|---|---|
| `project_id` | `string` | **required** | The Google Cloud project ID (not the number or the display name) that holds everything. |
| `region` | `string` | `"asia-southeast1"` | The region for Cloud Run, Cloud SQL, Cloud Storage, Artifact Registry and Secret Manager (for example "asia-southeast1"). |
| `name` | `string` | `"logistics-tracker"` | The base name of everything created: the Cloud Run service is called exactly this, the jobs "NAME-migrate" and "NAME-worker", the Cloud SQL instance "NAME-db" (unless `database_instance_name` is set), the service accounts "NAME-run", "NAME-deploy" and "NAME-sched". At most 20 characters, so that every service account ID fits Google's 30. |
| `labels` | `map(string)` | `{}` | Extra labels added to every resource that takes labels, on top of app=NAME and managed-by=terraform. |
| `artifact_keep_count` | `number` | `20` | How many of the newest image versions Artifact Registry always keeps, whatever their age. |
| `artifact_untagged_retention_days` | `number` | `7` | Untagged image versions (what is left when a tag moves, and the intermediate manifests of a build) older than this many days are deleted, unless they are among the artifact_keep_count newest. |
| `artifact_max_age_days` | `number` | `90` | Image versions older than this many days are deleted, unless they are among the artifact_keep_count newest. |
| `artifact_cleanup_dry_run` | `bool` | `false` | When true, Artifact Registry only logs what the cleanup policies would delete and deletes nothing. |

### Cloud SQL

| Variable | Type | Default | What it is |
|---|---|---|---|
| `database_version` | `string` | `"POSTGRES_18"` | The PostgreSQL major version, as Cloud SQL names it. |
| `database_edition` | `string` | `"ENTERPRISE"` | ENTERPRISE or ENTERPRISE_PLUS. PostgreSQL 16 and later default to ENTERPRISE_PLUS, which allows only the db-perf-optimized-N-* tiers and costs several times more, so this module says ENTERPRISE explicitly (the shared-core and db-custom-* tiers need it). |
| `database_tier` | `string` | `"db-f1-micro"` | The Cloud SQL machine type. The default is the cheapest, shared-core, with 25 connections: the three settings below are sized for it. |
| `database_availability_type` | `string` | `"ZONAL"` | ZONAL (one zone, restarts on maintenance) or REGIONAL (a standby in another zone, automatic failover, about twice the price). |
| `database_disk_size_gb` | `number` | `10` | The starting size of the SSD in GB (10 is the least). |
| `database_disk_autoresize_limit_gb` | `number` | `50` | The size past which the disk stops growing, in GB. 0 means no limit. |
| `database_backup_start_time` | `string` | `"18:00"` | When the daily automated backup window opens, as HH:MM in UTC. The default, 18:00, is 02:00 in Singapore. |
| `database_retained_backups` | `number` | `14` | How many automated daily backups to keep (the oldest is deleted when a new one is taken). |
| `database_pitr_retention_days` | `number` | `7` | How many days of write-ahead log to keep for point-in-time recovery. |
| `database_final_backup_retention_days` | `number` | `30` | When the instance is deleted, take one last backup and keep it this many days (1 to 365), and keep the automated backups that exist. |
| `database_maintenance_day` | `number` | `7` | The day of the week Cloud SQL may apply updates and restart the instance (about a minute), 1 = Monday to 7 = Sunday. |
| `database_maintenance_hour` | `number` | `19` | The hour (0 to 23, UTC) the one-hour maintenance window opens. |
| `database_maintenance_track` | `string` | `"stable"` | How early maintenance reaches this instance: "canary" (first), "stable" (two weeks later) or "week5". |
| `database_flags` | `map(string)` | `{}` | Extra PostgreSQL flags (name = value, both strings). |
| `database_ssl_mode` | `string` | `"ENCRYPTED_ONLY"` | Which connections the instance accepts. |
| `database_connector_enforcement` | `string` | `"NOT_REQUIRED"` | REQUIRED makes the instance refuse any connection that does not come through a Cloud SQL connector or the Auth Proxy. |
| `database_instance_name` | `string` | `null` (`"NAME-db"`) | The name of the Cloud SQL instance, when it should not be `NAME-db`. It is part of the connection name, so changing it later replaces the instance; and Cloud SQL does not free a deleted instance's name for about a week. |
| `database_name` | `string` | `"logistics"` | The name of the PostgreSQL database the application uses. |
| `database_user` | `string` | `"logistics_app"` | The PostgreSQL user the application connects as. |
| `deletion_protection` | `bool` | `true` | Refuse to delete the Cloud SQL instance and the Cloud Run service and jobs: Terraform will not destroy them, and Cloud SQL itself refuses a deletion from the console, gcloud or the API. To tear down, set this to false and apply, then destroy (README.md, "Teardown"). |

### Photo bucket and secrets

| Variable | Type | Default | What it is |
|---|---|---|---|
| `photo_bucket_name` | `string` | `null` | The name of the photo bucket. |
| `photo_bucket_location` | `string` | `null` | Where the photo bucket lives: a region, or a multi-region such as "ASIA". Null means var.region, next to the service. |
| `photo_noncurrent_retention_days` | `number` | `30` | The bucket keeps every version of a photo file. |
| `smtp_secret_placeholder` | `bool` | `true` | The same for the SMTP password secret (`NAME-smtp-password`): a placeholder first version so Cloud Run can start; add the real value, then set this to false (refused without `smtp_username`). |
| `microsoft_secret_placeholder` | `bool` | `true` | Put a placeholder in the first version of the Microsoft client secret, so that Cloud Run can start before you have added the real value (a revision cannot reference a secret that has no versions). |

### Cloud Run service

| Variable | Type | Default | What it is |
|---|---|---|---|
| `placeholder_image` | `string` | `"us-docker.pkg.dev/cloudrun/container/hello"` | The image the service and both jobs are created with. |
| `allow_public_access` | `bool` | `true` | Let anyone on the internet reach the service (roles/run.invoker for allUsers). |
| `min_instances` | `number` | `0` | Instances kept running when there is no traffic. |
| `max_instances` | `number` | `3` | The most instances Cloud Run will start for each revision (a release runs two revisions at once, and the database budget counts both). |
| `gunicorn_workers` | `number` | `1` | Worker processes in each instance (WEB_CONCURRENCY). |
| `gunicorn_threads` | `number` | `2` | Threads in each worker (GUNICORN_THREADS). |
| `cpu` | `string` | `"1"` | vCPUs for each web instance: 1, 2, 4, 6 or 8. |
| `memory` | `string` | `"2Gi"` | Memory for each web instance, for example "2Gi" or "1536Mi". 2Gi is recommended and 1Gi (what two workers' worst-case photo decoding just fits) is the least: the plan fails below what gunicorn_workers need. |
| `cpu_always_allocated` | `bool` | `false` | Instance-based billing: give each instance CPU for as long as it runs, not only while it handles a request. |
| `startup_cpu_boost` | `bool` | `true` | Give a starting instance extra CPU until it is ready, which shortens a cold start. |
| `request_timeout_seconds` | `number` | `300` | How long Cloud Run lets one request run, from 120 to 3600 seconds (never less than gunicorn's own 120-second timeout, so that gunicorn, not Cloud Run, ends a stuck request). |
| `execution_environment` | `string` | `"EXECUTION_ENVIRONMENT_GEN2"` | EXECUTION_ENVIRONMENT_GEN2 (a full Linux kernel, like the Docker images this was tested in; a slower cold start for some services) or EXECUTION_ENVIRONMENT_GEN1 (a gVisor sandbox, faster to start, with emulated system calls). |
| `health_check_path` | `string` | `"/api/health"` | The path of the startup probe. It asks the database too, so a revision that cannot reach it never takes traffic. |
| `liveness_check_path` | `string` | `"/api/live"` | The path of the liveness probe, which restarts an instance that stops answering. It does not ask the database (an outage must not restart every healthy instance) and the application answers it whatever `Host` is sent. Keep it one of the application's three probe paths: on any other path an unlisted `Host` is a `400`. |
| `candidate_tag` | `string` | `"candidate"` | The Cloud Run traffic tag the pipeline gives the new revision for its smoke test, which reaches it at https://TAG---NAME-PROJECTNUMBER.REGION.run.app. |

### Public address

| Variable | Type | Default | What it is |
|---|---|---|---|
| `public_base_url` | `string` | `null` | The address people type, with https:// and no path or trailing slash (PUBLIC_BASE_URL). |
| `custom_domain` | `string` | `null` | A domain name to serve the site on, for example "logistics.example.edu.sg", as the public address (unless public_base_url is set). |
| `create_domain_mapping` | `bool` | `false` | Create a Cloud Run domain mapping for custom_domain. |
| `extra_allowed_hosts` | `list(string)` | `[]` | Host names to add to ALLOWED_HOSTS besides the public address, the run.app address and the candidate tag's address, which are always there. |

### Application settings (plain environment variables)

| Variable | Type | Default | What it is |
|---|---|---|---|
| `microsoft_tenant_id` | `string` | `""` | The Entra directory (tenant) ID (MS_TENANT_ID). Your own directory, never `common`, `organizations` or `consumers`: a plan refuses those, because the application would not start with them. Blank is allowed until the app registration exists. |
| `microsoft_client_id` | `string` | `""` | The Entra app registration's application (client) ID (MS_CLIENT_ID). |
| `email_from_name` | `string` | `"NTUSU Logistics Tracker"` | The display name on the application's emails (EMAIL_FROM_NAME). |
| `smtp_host` | `string` | **required** | The SMTP server (SMTP_HOST). All email goes through SMTP (`EMAIL_TRANSPORT=smtp` is fixed in `cloud_run.tf`; the Microsoft Graph transport and its `email_transport` input were removed on 15 Dec 2026). For Amazon SES: `email-smtp.REGION.amazonaws.com`, in the region where the sender is verified. |
| `smtp_port` | `number` | `587` | The SMTP port (SMTP_PORT), STARTTLS. |
| `smtp_username` | `string` | `""` | The SMTP user name (SMTP_USER), not a secret. For Amazon SES: the access key ID of the IAM user made for sending. The password is the secret `NAME-smtp-password`. Email does **not** stay off while this is blank or the secret holds its placeholder: the server refuses each message, and after six attempts it is marked failed for good (only a manual retry sends it). Fill both before anyone can use the application. `smtp_secret_placeholder = false` is refused without it. |
| `email_from_address` | `string` | `""` | The sender address (EMAIL_FROM_ADDRESS): an address the SMTP service may send as (Amazon SES: one on a verified domain or a verified address). |
| `initial_admin_email` | `string` | `""` | The email address invited as the first administrator when the migrate job finds no administrator (INITIAL_ADMIN_EMAIL). |
| `enable_django_admin` | `bool` | `false` | Serve the Django admin at /django-admin/ (ENABLE_ADMIN): the break-glass way in, to be switched on only while it is needed (`deploy/gcp/README.md`, "If nobody can sign in"). |
| `mcp_enabled` | `bool` | `true` | Serve the AI assistant endpoint at /api/mcp (MCP_ENABLED). |
| `mcp_rate_limit_per_minute` | `number` | `120` | Requests per person per minute at /api/mcp, all of a person's access keys together (MCP_RATE_LIMIT_PER_MINUTE); 0 turns the limit off. Counted in the database and shared by every instance, in a fixed one-minute window (a burst of up to twice the figure is possible across a boundary). |
| `alert_email` | `string` | `""` | Where alerts go. Blank creates no monitoring. Set it **after the first deploy has worked**: before that the placeholder worker image fails every scheduled run, and a custom domain may not have its certificate yet. |
| `uptime_check_host` | `string` | `null` | The host the uptime check asks. Null is the public address. Set it to the run.app host while a custom domain's certificate is still being issued, then back to null. |

### Jobs and the worker schedule

| Variable | Type | Default | What it is |
|---|---|---|---|
| `jobs_cpu` | `string` | `"1"` | vCPUs for the migrate and worker jobs. |
| `jobs_memory` | `string` | `"512Mi"` | Memory for the migrate and worker jobs. |
| `migrate_job_timeout_seconds` | `number` | `900` | How long the migrate job may run before Cloud Run stops it (60 to 86400). |
| `worker_job_timeout_seconds` | `number` | `300` | How long one worker pass may run before Cloud Run stops it (60 to 86400). |
| `worker_schedule` | `string` | `"* * * * *"` | How often Cloud Scheduler starts a worker pass, in cron format. |
| `worker_schedule_enabled` | `bool` | `true` | Whether Cloud Scheduler is running the worker job. |
| `worker_on_demand` | `bool` | `false` | Start the worker job as soon as the application queues an email (WORKER_TRIGGER_JOB), so mail leaves in seconds; grants the web service's account `roles/run.invoker` on the worker job only. The scheduled pass stays as the safety net (retries, the hourly reminders, the weekly digest), so `worker_schedule` can then be slow, for example `*/15 * * * *`. |
| `scheduler_region` | `string` | `null` | The region of the Cloud Scheduler job, if Cloud Scheduler is not available in var.region. |

### GitHub Actions

| Variable | Type | Default | What it is |
|---|---|---|---|
| `github_repository` | `string` | **required** | The GitHub repository whose Actions workflows may deploy, as OWNER/NAME, spelt exactly as GitHub spells it (case matters: it is compared with the repository claim in the workflow's token). |
| `github_repository_id` | `string` | `null` | The repository's numeric ID (`gh api repos/OWNER/NAME --jq .id`). Strongly recommended, not required: a plan warns while it is null (a name can be reused, an ID cannot). |
| `github_branch` | `string` | `"main"` | Only workflow runs on this branch may deploy (the token's ref must be refs/heads/BRANCH). |
| `github_environment` | `string` | `"production"` | Only jobs that declare this GitHub environment (`environment: production` in the workflow) may deploy. |
| `workload_identity_pool_id` | `string` | `"github"` | The ID of the Workload Identity pool: 4 to 32 lower-case letters, digits and hyphens, starting and ending with a letter or digit, and **not starting with `gcp-`** (Google reserves that prefix; a plan refuses it). |
| `workload_identity_provider_id` | `string` | `"github-actions"` | The ID of the provider inside the pool (the GitHub Actions identity provider). Same rules as the pool's. |

## Outputs

| Output | What it is |
|---|---|
| `github_repository_variables` | The block to paste into the repository's Actions variables: `GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT`, `GCP_ARTIFACT_REPOSITORY`, `GCP_SERVICE`, `GCP_MIGRATE_JOB`, `GCP_WORKER_JOB` and `GCP_CANDIDATE_TAG`. Print it with `terraform output -raw github_repository_variables`. |
| `microsoft_redirect_uri` | `PUBLIC_BASE_URL/api/auth/microsoft/callback`: register it on the Entra app registration. |
| `service_url`, `public_base_url`, `allowed_hosts` | Cloud Run's address for the service, the address the application is told is its own, and the host names it accepts. |
| `artifact_registry_path` | `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY`: where images are pushed (append `/IMAGE:TAG`). |
| `runtime_service_account`, `jobs_service_account`, `deployer_service_account`, `scheduler_service_account` | The four accounts: the web service's, the jobs', the pipeline's and the scheduler's. |
| `workload_identity_provider`, `workload_identity_attribute_condition` | The provider's full name, and the condition a token must satisfy (read it once and check it says what you expect). |
| `database_instance_connection_name`, `database_name`, `database_user`, `database_max_connections` | For the Cloud SQL Auth Proxy, and the connection budget as the plan checked it. |
| `photo_bucket` | The bucket's name. |
| `secret_ids` | The three Secret Manager secret names. |
| `worker_schedule` | The Scheduler job's name, region, cron, whether it is running, and whether the web service also starts the worker itself (`on_demand`). |
| `dns_records` | The records to create for a custom domain mapping (empty unless `create_domain_mapping`). |

`GCP_ARTIFACT_REPOSITORY` is the repository's **ID** (`logistics-tracker`), not a path: the pipeline builds the
image path from `GCP_REGION`, `GCP_PROJECT_ID` and it, as `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/IMAGE`.
`GCP_CANDIDATE_TAG` is the Cloud Run traffic tag the pipeline must give the new revision for its smoke test
(default `candidate`): the tag's address is in `ALLOWED_HOSTS`, and Django answers any other host name with `400`.

## Who may do what

Four service accounts, none with an owner, editor or admin role. Every role is granted on the resource it
protects where Google allows that, not on the project. The web service and the two jobs run as **different**
accounts, so that each can read only the secrets it uses: the web service (the one workload the internet can
reach) never sends mail, so it cannot read the SMTP password, and the jobs never sign anyone in, so they cannot
read the Microsoft client secret. (`secrets.tf` says why each workload needs what it does.)

| Principal | Role | On | Why |
|---|---|---|---|
| Web service (`NAME-run`) | `roles/cloudsql.client` | The project | Connect to Cloud SQL through the connector. Cloud SQL instances have no IAM policy of their own, so this is project-wide: it is why the project should hold only this application. |
| | `roles/secretmanager.secretAccessor` | Three secrets: `SECRET_KEY`, `DB_PASSWORD`, `MS_CLIENT_SECRET` | Read the secrets Cloud Run passes the service as environment variables. Not the SMTP password: the service queues mail and never sends it. Cloud Run checks this when a revision is created and when an instance starts. |
| | `roles/storage.objectUser` | The photo bucket | Read, write, list and delete photo objects. No bucket settings, no IAM, no object ACLs, no other bucket. |
| Jobs (`NAME-jobs`) | `roles/cloudsql.client` | The project | The same, for the `migrate` and `worker` jobs. |
| | `roles/secretmanager.secretAccessor` | Three secrets: `SECRET_KEY`, `DB_PASSWORD`, `SMTP_PASSWORD` | The worker job sends the mail and both jobs use the database. Not the Microsoft client secret: nothing a job does signs anyone in. (The `migrate` job is given only the first two as variables but, running as the same account, could read the third through the API: it is not reachable from the internet, and a third account for it would buy little.) |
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
- the run is on the branch `github_branch` (default `main`): the token's `ref` is `refs/heads/main`, so a pull
  request, another branch and a tag are all refused;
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

All parts that are set must hold; setting either of `github_branch` and `github_environment` to `null` drops that
one rule (not both). The environment rule is what lets GitHub's own protections (required reviewers, a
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

Every request thread holds a database connection, and PostgreSQL's `max_connections` depends on the tier's
memory: 25 for `db-f1-micro`, 50 for `db-g1-small`, 100 from 3.75 GB, 200 from 6 GB, 400 from 7.5 GB, then more. The
service can hold at most `max_instances x workers x threads` connections **for each revision that is running**,
the jobs 2 and PostgreSQL and Cloud SQL's own tools some, so the plan refuses a service where

    2 (revisions) x max_instances x (gunicorn_workers x gunicorn_threads) + 2 (jobs) + 10 (headroom) > max_connections

Cloud Run's `max_instance_count` applies **per revision**, and a release always runs two: the pipeline stages the
new revision beside the one that serves, moves traffic, and the old revision's instances stay up until Cloud Run
retires them, which can take many minutes (a rollback does the same the other way round). They keep their
connections for that time, because Django closes a connection only when a request starts or ends on its thread, so
an instance that no longer gets requests still holds everything it opened. Under steady load both revisions can
be full at once; counting only one would let the new instances fail with `too many connections` during the deploy
window, while the plan passed.

| Tier | max_connections | Most instances at 1 worker x 2 threads (the default) | at 2 x 4 (the image's own) |
|---|---|---|---|
| `db-f1-micro` | 25 | 3 | none |
| `db-g1-small` | 50 | 9 | 2 |
| `db-custom-1-3840` | 100 | 22 | 5 |

(Each Cloud Run instance may also hold at most 100 connections to one Cloud SQL instance.) If you set
`max_connections` in `database_flags`, that value is used instead of the tier's default. A tier whose memory the module
cannot work out from its name (it knows the two shared-core tiers, `db-custom-*` and `db-perf-optimized-*`) needs
the flag set, and the plan says so.

### Connector enforcement

`database_connector_enforcement = "REQUIRED"` makes the instance refuse every connection that does not come
through a Cloud SQL connector. It is a second lock on a door that is already closed (there are no authorised
networks), and it is **not the default** because Google does not document that Cloud Run's built-in connection
works with it. After the first successful deploy, try it: set it to `REQUIRED`, apply, and check that
`/api/health` still answers 200. If the service stops reaching the database, set it back.

### Cost

The things that cost money while nobody is using the site, so that none is a surprise: the Cloud SQL instance
(it runs all the time; this is nearly all of it), a Cloud Run `min_instances` above 0, the photo bucket's
storage (including the old versions it keeps, below) and the four Secret Manager secrets. Cloud Scheduler's
single job is normally within its free allowance (three jobs per billing account). Cloud Run at `min_instances = 0` costs nothing idle, at the price of a
cold start of several seconds on the first request after a quiet spell. Use Google's pricing calculator for
figures: they change, and none is written here.

## Photos

The bucket is private in every way Cloud Storage can express (uniform bucket-level access, public access
prevention enforced, no CORS, no object ACLs), and the only account that can read or write it is the runtime
account. Browsers never see the bucket: the application serves each photo after checking the person's permission.

**Versioning is on**, so a file that the application deletes or overwrites is kept as a noncurrent version for
`photo_noncurrent_retention_days` (30) and then erased by a lifecycle rule. Cloud Storage's own soft delete (7
days by default) comes on top. To bring a deleted photo back inside that window, an operator lists the noncurrent
versions (`gcloud storage ls --all-versions gs://BUCKET/items/ITEM_ID/`) and copies the one wanted back to its
live name (`gcloud storage cp gs://BUCKET/PATH#GENERATION gs://BUCKET/PATH`). The database row of a photo the
application deleted is gone, so a restored file reaches the application only if the row is restored too (from a
database backup); the file alone is an orphan that `prune_item_images` would remove.

## Rotating a secret

- **Microsoft client secret** (Entra secrets expire): add a new version with `gcloud secrets versions add`
  (above). It is picked up by each instance as it starts, so the running ones have to be replaced (below).
  Disable the old version once nothing uses it.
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
changes a file the workflow does not ignore (anything but Markdown, `docs/` and `.github/dependabot.yml`), which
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

Cloud SQL keeps a final backup for `database_final_backup_retention_days` (30) and the automated backups that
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
database, too little memory for the workers, an edition that does not suit the tier, high availability on a
shared-core tier, a candidate-tag address too long for a DNS label, a malformed repository name, a provider with
neither branch nor environment, a pool or provider ID that Google would refuse (`gcp-` prefix, wrong length, a
hyphen at either end), and so on, and that the two warnings (a shared-core database, no repository ID) fire.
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
