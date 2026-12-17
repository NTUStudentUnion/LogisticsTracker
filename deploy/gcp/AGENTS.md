# Deployment (`deploy/`, `.github/`)

How the system is deployed and checked: the Cloud Run image, Terraform, the release script, the Deploy workflow, and the CI and Dependabot configuration. The operations guide for people is `deploy/gcp/README.md`. Docker Compose (`compose.yaml`) is for development only; there is no other way to run production. The commands for checking these locally are in the root `AGENTS.md`, section 6.

## Deployment

**The Cloud Run image** (`deploy/gcp/Dockerfile`, built from the repository root) is how production runs
(until 15 Dec 2026 a Docker Compose production stack with Caddy was a second route; it was removed, see
`docs/decisions.md`): one container with Django (gunicorn, `gunicorn.conf.py`) serving the API and the built
SPA, so there is no proxy in front. Stages: `web` (`yarn build`, then
`precompress.mjs`), `python-base` (the digest-pinned python 3.13-slim that `venv` and `runtime` both start from),
`uv` (the version-pinned uv image, a stage so Dependabot can read it), `venv`
(`uv sync --frozen --no-dev`), `runtime` (uid 10001, `HOME=/tmp`,
`PORT=8080`, `SPA_DIST_DIR=/app/spa`, `collectstatic` and `compileall` done at build, `/app` owned by root so
nothing can be written there). It writes **only to `/tmp`** and was run with `--read-only --tmpfs /tmp`. It has
no `/data/media`: photos go to Cloud Storage (`MEDIA_BACKEND=gcs`), and with `filesystem` left on by mistake an
upload fails with `Permission denied` instead of filling memory that Cloud Run throws away. Its `HEALTHCHECK`
(Docker only; Cloud Run uses its own probes) asks `/api/health`. Cloud Run reserves some URL paths that end in
`z`, so anything probed through its front end (probes, `smoke.sh`) uses `/api/health`; `/healthz` stays for
Docker and Compose. Cloud Run's startup probe asks `/api/health` (the database must answer before a
revision takes traffic) and its liveness probe `/api/live` (no database, so an outage does not restart every
instance); both are answered whatever `Host` the probe sends (see Gotchas, below).

**The database connection budget, and the optional pool.** The plan refuses a service where `2 (revisions) x
max_instances x workers x C + 2 (jobs) + 10 (headroom)` exceeds the tier's `max_connections`, where `C` is
`gunicorn_threads` (no pool, the default) or `min(database_pool_size, gunicorn_threads)`. `database_pool_size`
(default 0) becomes `DB_POOL_MAX_SIZE` in `web_env` **only** (never `plain_env`: the jobs share that, and a job is
one short process), and only when above 0, so a plan with the default has the environment it always had.
Its maximum, not its average, is what is counted: the pool shrinks and reconnects in background threads, which Cloud
Run does not run between requests (`cpu_always_allocated` false), so an idle instance may keep everything it
opened. `gunicorn.conf.py` logs the same `workers x min(pool, threads)` at start-up, and refuses a bad value of its
own (`preload_app` stays false, so each worker builds its own pool after the fork). What the application does
with the pool (503 on exhaustion, a check on every borrow, early release for a streamed photo) is in
`backend/apps/core/AGENTS.md`, "The connection pool"; the sizing arithmetic for the smallest tier is in
`README.md`, section 7. The tests are `terraform test` (exact limit with a pool, a pool larger than the threads
counts as the threads, off by default, web service only), and `test_deploy_contract.py`, which reads `web_env`
as written in `cloud_run.tf` (it follows the `merge(local.plain_env, ...)` shape: change one, change the other).

The dated record of what was verified by hand for the image and the pipeline, and what none of that can show, is in [`docs/verification.md`](../../docs/verification.md).

**Migrations run while the previous revision is still serving.** The pipeline executes the `migrate` job
(`migrate --noinput && seed_defaults`) before it moves any traffic, and a rollback puts the old code on the
newer schema, so a migration has to work under the code that is live when it is applied: expand first, contract
in a later release. The rule, the `db_default` fix for a new `NOT NULL` column, and the test that enforces it
(`test_migration_safety.py`, with a `# deploy-safe: <reason>` marker for the rare operation that is safe) are in
`backend/AGENTS.md`, "Conventions to follow". It is what makes `gcloud run services update-traffic --to-revisions` a safe
rollback. If the `migrate` job fails the pipeline stops before any traffic moves and the previous revision keeps
serving; each migration is one PostgreSQL transaction, so a failed one leaves the schema as it was.

**The worker on Cloud Run** is the same image running `python manage.py run_worker --once`, as a Cloud Run job
that Cloud Scheduler starts every minute (task count 1, parallelism 1), and, with Terraform's `worker_on_demand`,
that the web service also starts at once whenever it queues an email (`backend/apps/notifications/AGENTS.md`, "Starting the worker when mail
is queued": the web service's account holds `roles/run.invoker` on that one job and `WORKER_TRIGGER_JOB` names it), in
which case the scheduled pass is only the safety net and `worker_schedule` can be `*/15 * * * *`. The code guarantees three things
(`backend/apps/notifications/AGENTS.md`): the execution **fails** (exit status 1) when a scheduled job or the delivery step raised; passes
may **overlap** (one that runs past the next minute, or a retried task) without sending a message or running a
job twice, and without one waiting for another; and SIGTERM ends the pass after the job or message in hand.
A pass is normally short (the due jobs and at most 50 emails, about a second each), so a task timeout of a few
minutes is enough; a mail server that hangs costs up to 20 seconds at each step of delivering a message (the SMTP
connection's timeout, `MAILERS` in `backend/config/settings.py`: smtplib applies it to connecting and to each
command, not to the whole message), and a pass that the timeout cuts off is harmless: it stops after the item in hand and the next pass does the rest.
Retries add little: the next pass starts within a minute, and a job that failed counts as having had its
turn, so `max_retries` of 0 is reasonable. Each running pass holds one database connection (the "2 (jobs)" in
the connection budget in `docs/decisions.md`); overlapping passes each add one while they last.

**The Google Cloud infrastructure** is `deploy/gcp/terraform/` (module documentation, IAM table and bootstrap in
its `README.md`; commands in section 6 of the root `AGENTS.md`). **Most of its settings are not inputs: they are
fixed, as locals with a comment each, in `terraform/settings.tf`** (cleanup policy, Cloud SQL backups and maintenance,
probe paths, timeouts, the deploying branch and so on); to change one, edit the local and apply. The inputs that
remain are in `variables.tf`, and `test_terraform_inputs_documented.py` keeps them equal to the README's tables and to
`terraform.tfvars.example`. One apply creates: Artifact Registry; Cloud SQL for PostgreSQL 18
(Enterprise edition, public IPv4 with **no** authorised networks, so a Cloud SQL connector is the only way in);
the private photo bucket (uniform access, public access prevention enforced, versioned, noncurrent versions
erased after 30 days); ten secrets (`SECRET_KEY` and the database password generated by Terraform, the
Microsoft sign-in certificate, the SMTP password and the Telegram bot's six empty containers filled by hand, each with
a placeholder first version so a revision can start); the web service's, the jobs', the deployer and the scheduler service accounts; a Workload Identity pool and provider for GitHub
Actions; the Cloud Run service and the `migrate` and `worker` jobs; and the Cloud Scheduler job that runs the
worker on `worker_schedule` (every minute by default). Once `alert_email` is set (after the first deploy has
worked, not before) it also creates monitoring (`monitoring.tf`): an email channel, an uptime check on
`/api/health` and three alerts (the site not answering, a failed worker execution, an email that "failed for
good"). Facts the pipeline depends on:

- The repository variables come from **one output**: `terraform output -raw github_repository_variables` prints
  `GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT`,
  `GCP_ARTIFACT_REPOSITORY` (the repository's **ID**; the image path is `REGION-docker.pkg.dev/PROJECT/ID/IMAGE`),
  `GCP_SERVICE`, `GCP_MIGRATE_JOB`, `GCP_WORKER_JOB` and `GCP_CANDIDATE_TAG`.
- **The candidate tag must be `GCP_CANDIDATE_TAG`** (default `candidate`): that tag's host name is in
  `ALLOWED_HOSTS`, and Django answers any other with `400`.
- **Terraform owns how things run; the pipeline owns the image and the traffic.** The service and both jobs
  ignore changes to their image, container name, `client` and `client_version`, and the service ignores
  `traffic`, so an apply never reverts a deploy or a rollback. It does **not** ignore the revision name `gcloud`
  writes into its template (`template[0].revision`): ignored, every setting change fails with `409: Revision
  named '...' with different configuration already exists`, because Terraform sends the live revision's name
  with the new settings (it happened on 15 Dec 2026). So the first plan after a deploy shows the name being
  cleared, and an apply then makes one idle revision; that is expected. So the pipeline must change **nothing else** on
  them (no `--memory`, `--set-env-vars`, `--command`): Terraform would revert it at its next apply. A setting
  changed in Terraform creates a revision that takes no traffic until the Deploy workflow next runs.
- The jobs' commands are Terraform's: `migrate` is `sh -c "python manage.py migrate --noinput && python manage.py
  seed_defaults"`, `worker` is `python manage.py run_worker --once`; the pipeline only updates their image.
- **Two service accounts, and each workload gets only the secrets it uses.** The web service runs as `NAME-run`
  (Terraform name `runtime`) and the two jobs as `NAME-jobs` (`jobs`); `local.web_secrets`, `migrate_secrets` and
  `worker_secrets` in `secrets.tf` say which of the ten secrets each is given as environment variables, and
  `runtime_accessor` / `jobs_accessor` grant the matching `secretAccessor` roles. The web service has no SMTP
  password (only the worker sends mail), and, **unless `telegram_webhook_enabled` is true**, no Telegram bot token
  or webhook secret either (it only queues Telegram messages; the two `deliver_pending`s are called by `run_worker`
  alone). The jobs have no Microsoft sign-in certificate and no Telegram gateway, webhook or login secret (only
  sign-in, the gateway, the webhook and Telegram login read them). The web service's list is the always list plus,
  behind `telegram_webhook_enabled`, a list of its own (`web_webhook_secret_names`: `TELEGRAM_WEBHOOK_SECRET`,
  `TELEGRAM_WEBHOOK_SECRET_PREVIOUS`, `TELEGRAM_BOT_TOKEN`), built as `concat(web_secret_names, var.telegram_webhook_enabled
  ? web_webhook_secret_names : [])`; the environment and the grants both follow `web_secrets`, so they follow the switch.
  `test_deploy_contract.py` holds this to the code (who reads `MS_CLIENT_CERTIFICATE`, `settings.TELEGRAM_BOT_TOKEN`,
  `settings.TELEGRAM_GATEWAY_SECRET`, the webhook secret and the login secret, who sends) and to both cases of the switch
  (`web_secrets_given(False)` and `(True)`: it checks the shape of the `concat` as written, then asserts the web service
  holds none of the three with it off and all three with it on, a job never holds a webhook secret and the worker holds
  the token in both), and `plan.tftest.hcl` to the plan. **A new secret** needs an entry in each
  workload list that uses it (and, if its name starts `TELEGRAM_`, it gets the Telegram placeholder version by itself,
  see below). The deployer may act as both accounts, the web service's `worker_on_demand` call is
  made as `NAME-run`, and the jobs' account also holds the photo bucket role because a one-off command
  (`prune_item_images`) is an execution of the worker job.
- The deploy job must run on `main` and declare `environment: production` with `permissions: id-token: write`:
  the provider's attribute condition requires the branch and the environment (each can be turned off with a
  variable), and the deployer holds `roles/run.developer` on the service and the two jobs, Artifact Registry
  writer on the repository and `serviceAccountUser` on the web service's account and on the jobs' account, and nothing else.
- Until the first deploy replaces the placeholder image the worker job cannot run, so its Scheduler executions
  fail every minute (`worker_schedule_enabled = false` silences it).

**The release script** (`deploy/gcp/release.sh IMAGE`) is the whole rollout of one image, as a script and not as
workflow steps so that its control flow can be tested and an operator can run it. It reads the settings from the
`GCP_*` variables (the names Terraform's output uses) and needs `gcloud`, `jq` and `curl`. In order: (1) read the
service and note which revisions serve; (2) `gcloud run jobs update` the `migrate` job to the image and
`gcloud run jobs execute --wait` it (a failure ends the run before any revision exists); (3) `gcloud run services
update --image IMAGE --no-traffic --tag CANDIDATE`, then read the tag's revision and address from
`status.traffic[]` of `gcloud run services describe --format=json` (a tag with no address there fails the run;
the address tested is its project-number form, see Gotchas) and check that traffic
did not move (it is put back, and the run fails, if it did); (4) `smoke.sh` against the candidate's address;
(5) `gcloud run services update-traffic --to-revisions REVISION=100 --remove-tags CANDIDATE`, then check it took;
(6) `smoke.sh` against the service's own address, putting traffic back on the previous revision if that fails;
(7) update the worker job's image. So **the previous revision keeps serving unless the new one passed its smoke
test at both addresses**, and a failure at (7) leaves the new revision serving with the worker one release behind
(the exit status is red). **A cancelled run is handled like a failure.** SIGTERM and SIGINT are trapped and
turned into an `exit` (143 and 130), so the `EXIT` trap, `finish`, runs (dash, `/bin/sh` on Ubuntu, runs an
`EXIT` trap only for an exit, never for death by a signal it has no trap for). `finish` puts traffic back on
the previous revision when `unverified` is set and the run did not succeed. `unverified` is set **before** the
`update-traffic` call of step 5 (a signal that arrives during a foreground call is acted on only after it
returns, by which time the move may have happened) and cleared when the live smoke test passes, or when traffic
has been put back (`restore_traffic` clears it first, so nothing retries behind its back) or is known not to have
moved. So a stop between the move and a passed live check, whether a signal or a failure that has no explicit
rollback (the service cannot be read, or reports no address), restores traffic, and a stop after it (the worker
update) does not: undoing a revision that passed both smoke tests because one job update was cut short would be
worse. The smoke tests run in the background and are waited for (`run_smoke`), because a shell acts on a trap
while a foreground command runs only when it finishes and a smoke test can wait minutes for a cold start; the
trap kills the one in hand. `finish` ignores further INT and TERM (the runner follows SIGINT with SIGTERM). What
no test can show: whether GitHub's runner delivers either signal to the script when a run is cancelled, and a
SIGKILL (the runner's last resort, or the job's timeout) runs nothing, so the script's header and the guide
say to read where traffic is after a killed run. It never touches the service's IAM (`services update`, not `run deploy`, which can
prompt about and set `--allow-unauthenticated`, a right the deployer does not have). It writes a Markdown summary
to `$GITHUB_STEP_SUMMARY` (or the terminal) whatever happened, with the command to roll back by hand, and
`revision` and `url` to `$GITHUB_OUTPUT`. `deploy/gcp/tests/release.test.sh` runs it against a fake `gcloud`
that models the documented behaviour (including `--no-traffic` pinning traffic that followed `latest`) and
proves each of: migrate fails (nothing deployed), the revision cannot start, the smoke test fails, traffic does
not move, a promotion that does nothing or half-happens, the live smoke test failing (rolled back, and "could not
be put back" said plainly), the worker update failing, a run cancelled at each stage (the fake `gcloud` and fake
smoke test send the script a real SIGTERM or SIGINT from inside the call it is waiting for, and the tests check
the exit status, that the smoke test was stopped and not waited for, where traffic ended up and the summary), and
bad settings. It was checked by mutation (six deliberate breaks such as dropping `--no-traffic`, ignoring a failed
smoke test, updating the worker early, and for the signals six more: no restore in `finish`, a guard that is never
cleared, a guard set only after the move, a smoke test run in the foreground, no `TERM` trap, a `finish` that does
not ignore a second signal: each fails the suite) and under busybox `ash` and `dash`. The host's Git Bash has no
`jq`, so run the suite in a container (a Debian image with `jq` gives `dash`, Alpine gives `ash`). The fake is the weak point: it is only as right as
`gcloud ... --help` and the field names in its client library (`status.traffic[].revisionName/tag/url/percent`,
checked against gcloud 595.0.0); **no real `gcloud run` command has been run against Google Cloud**.

**The Deploy workflow** (`.github/workflows/deploy.yml`) runs on every push to `main` and by hand. Jobs:

1. `ci`: the reusable `ci.yml` ("CI and Dependabot", below). Nothing deploys unless every job in it is green.
2. `deploy`, `needs: ci`, **skipped, not failed, while the repository variable `GCP_PROJECT_ID` is unset** (and
   on any ref but `main`); a sibling job `not-configured` then writes "Not deployed" to the run summary, so a
   skipped deploy explains itself. Merging the workflow before Terraform has been applied therefore leaves
   main green. Once the project is set, a missing variable fails the job with the names of those missing.
   It declares `environment: production` (the Workload Identity provider checks it; GitHub's required
   reviewers and branch rules attach to it, and a required reviewer holds the job, and the deploy lock, until
   approved), `permissions: contents: read, id-token: write` (**the only job with `id-token: write`**; the
   workflow default is `contents: read`) and `concurrency: deploy-production` with `cancel-in-progress: false`:
   one deploy at a time, a running one is never cancelled half way by a newer push (a killed migration or
   traffic move is the dangerous case; a person who cancels one by hand is covered by `release.sh`'s traps,
   described above, within the limits stated there), and of several waiting runs only the newest starts, which
   is fine because it contains the others.
3. Steps: check the variables; checkout; `google-github-actions/auth` (Workload Identity Federation from the
   repository **variables**, `token_format: access_token`; **no secrets and no key file**); `setup-gcloud`;
   `docker/login-action` to `REGION-docker.pkg.dev` as `oauth2accesstoken` with that token; Buildx;
   `docker/build-push-action` (`deploy/gcp/Dockerfile`, context `.`, `provenance: false`, tag
   `REGION-docker.pkg.dev/PROJECT/REPOSITORY/app:FULL_COMMIT_SHA`, the `cloud-run-image` GitHub Actions cache
   that the CI `image` job fills); then `sh deploy/gcp/release.sh "$IMAGE"`. The image is the commit's SHA, so
   the tag names exactly what runs and a rollback is `update-traffic` to an older revision, never a rebuild. The
   job's environment URL and the run summary (image and digest, the revision, the address, what traffic
   served before, the rollback command) come from the script.
4. Every setting reaches the steps as an **environment variable** from `vars.*` (job `env:`), and no
   `${{ }}` holding user-controlled text is used inside a `run:` (actionlint checks that too), so a branch or
   commit message cannot inject into a shell. Nothing prints a secret, because there are none: the access
   token is an input to `docker/login-action` only.

`paths-ignore` for `**.md`, `docs/**`, `.github/dependabot.yml` and `telegram-bot/**` (the bot does not run on Cloud
Run: `deploy-bot.yml` deploys it, on those paths only) means a push that touches **only** those
starts no Cloud Run deploy at all (no CI either, from this workflow); a push that touches anything else deploys, `deploy/gcp/**` and
`deploy/gcp/terraform/**` included (a Terraform change to the service only takes effect at the next deploy).
Third-party actions are limited to `actions/*`, `docker/*`, `google-github-actions/*`, `hashicorp/*` and
`astral-sh/*`, at a major tag (`@v7`); Dependabot proposes the bumps (`docs/decisions.md` says why tags and not SHAs).
**Re-running an old run deploys that run's commit**, because the image is built from `github.sha`: to go back,
use the rollback command from the run summary instead (`gcloud run services update-traffic SERVICE
--to-revisions=REVISION=100`).

**Operating the Google Cloud deployment** is `deploy/gcp/README.md` (first set-up, releases, rollback, logs,
one-off commands, break-glass, restores, cost, security, teardown, and a plain list of what has not been
verified). It is checked against `gcloud --help` (595.0.0) and Docker, not against Google; keep it equal to the
code. The facts that the code and the guide share:

- **The first deployment has an order.** Bootstrap (three APIs and the state bucket); `terraform apply` with the
  placeholder image; the repository variables; the Entra redirect URI, the sign-in certificate's key into
  Secret Manager and the certificate on the app registration; a second apply (Microsoft IDs, `initial_admin_email`, `microsoft_certificate_placeholder = false`); the
  Deploy workflow; the first sign-in. `initial_admin_email` has to be set **before** the first deploy, because
  the `migrate` job runs `seed_defaults`, which calls `seed_initial_admin`: that acts only while no *active*
  administrator exists, and only for an email that is new or whose role is not Admin. It does **not** reactivate a
  deactivated Administrator, although it still prints "Initial administrator: ..." (found while writing the guide;
  the guide gives a job that does it).
- **A one-off command is a job execution.** `gcloud run jobs execute` can replace a job's *arguments* (`--args`) and
  add environment variables (`--update-env-vars`) for one execution, not its command. The worker job's command is
  `python`, so `--args=manage.py,COMMAND,...` runs any management command; a value with a comma needs `gcloud`'s
  `^#^a#b` list syntax. The arguments and variables are recorded with the execution, so a secret in them is
  exposed (the guide says so where it matters).
- **Break-glass.** In order: a job that reactivates a person or clears `microsoft_oid`, or a new
  `initial_admin_email` and the `migrate` job (no password, nothing exposed); last, the Django admin
  (`enable_django_admin`, which sets `ENABLE_ADMIN`, default false; a temporary administrator from
  `createsuperuser --noinput` with `DJANGO_SUPERUSER_PASSWORD`; switched off again afterwards).
- **Backups.** Cloud SQL automated backups (14 kept) and point-in-time recovery (7 days) for the database; a
  backup restore overwrites the instance in place, a point-in-time restore is always a **new** instance
  (`gcloud sql instances clone --point-in-time`). Photos: bucket versioning (noncurrent versions erased after 30
  days) on top of Cloud Storage's soft delete. There are no backup scripts. The database
  and the photos are separate, so restoring one can leave the other out of step (a database restore does
  not touch the bucket, and a photo restored from a noncurrent version has no row unless the row is restored).

Photo storage is set by `MEDIA_BACKEND` (`filesystem` by default, for development; `gcs` with `GS_BUCKET_NAME`,
which Terraform sets), documented in `.env.example`. With `gcs` the bucket must be private (public access
prevention on) and the service account (ADC; no key in the environment) needs object read, write and delete on
it. The development stack keeps photos on the named volume `media`, mounted at `/data/media` in `api` only.

The application enforces its own request limits: the photo upload checks its declared size before reading
the body (`ItemImageViewSet.perform_authentication`, with the exact 10 MB limit and a plain-words `413`), and
the MCP view bounds its own body (1 MiB). Nothing in front of the service enforces a body limit on its behalf,
so the application's own limits are the ones that count.

**The MCP endpoint (`/api/mcp`)** is part of the `api` service and needs nothing else (`deploy/gcp/README.md`,
section 15, is the operator's guide). It needs no route of its own: Django serves it (with and without the
trailing slash, no redirect), and the `Authorization` header reaches it untouched. The OAuth discovery
documents (`/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server`, with anything
beneath them) go to Django; every **other** path an OAuth-minded MCP client probes by default
(`/.well-known/oauth-*`, `/.well-known/openid-configuration*`, and `/authorize`, `/token` and `/register`
**with anything beneath them**: `/token/x` too, `/tokens` not) is a plain `404` from `SpaMiddleware`, because
this server's own endpoints live elsewhere (`/oauth/authorize` is a SPA route and the rest are under
`/api/oauth/`) and the single-page-app fallback would otherwise answer each probe with `index.html` and a `200`
(the Vite dev server does the same, see `backend/apps/core/AGENTS.md`, so the development address behaves like
production). The OAuth endpoints themselves are under `/api/*`, so they need no route of their own.

`MCP_ENABLED` and `MCP_RATE_LIMIT_PER_MINUTE` are Terraform's `mcp_enabled` and `mcp_rate_limit_per_minute` on
Cloud Run and take effect with the next deploy (the development Compose file passes them through too, and an
`api` container has to be **recreated**, `docker compose up -d`, to see a change: `restart` keeps its old
environment). Ways to cut access, from narrow to wide:

1. **One key or one connection:** its owner revokes the key, or disconnects the assistant, on their Profile
   page (immediate). A disconnect also revokes the assistant's access tokens at once.
2. **All of a person's keys and connections:** deactivate the user (immediate, and it also ends their
   sign-in). This is **reversible**: reactivating them revives every key and connection that has not expired
   or been revoked. An administrator cannot revoke another person's key in the app (revoking is the owner's
   act, see `backend/apps/accounts/AGENTS.md`), so for a key that has leaked, revoke first: an operator runs a
   Cloud Run job execution that calls `services.revoke_token(token, token.user)` (and
   `oauth.disconnect(connection, connection.user)` for a connection, the same call the Profile page makes;
   the audit entry names the owner as the one who revoked it). `deploy/gcp/README.md`, sections 8 and 15, has
   the commands, including one for when only the key string is known (it is hashed on the operator's machine,
   so the key never reaches a job's recorded arguments).
3. **Everything:** `MCP_ENABLED=false` (the endpoint **and the OAuth protocol endpoints** answer `404`; keys
   and connections stay valid and work again when it is switched back; the web app, the consent API and the
   Profile page are unaffected, so a person can still disconnect).

The rate limit is counted in the database and shared by every instance, see `backend/apps/mcp/AGENTS.md`. Whether a key is valid is stored in the
database, so restoring a backup restores the keys as they were then: a key revoked after the backup was taken
works again. `api` logs one INFO line per tool call (tool name, who ran it as a kind and an id, `AccessToken:<id>` for a key or
`TelegramPrincipal:<id>` for the bot, write or not, failed or not) and never an argument, a result or a key.

**The Telegram bot** (`deploy/gcp/README.md`, section 16, is the operator's guide to option A, Telegram Serverless, and
section 17 to option B, a webhook straight to the site; the design is `backend/apps/telegram/AGENTS.md`) can be hosted
**two ways, one at a time** (a bot has one webhook). **Option A** is two deployments. The **site's side** (the gateway
`POST /api/telegram/gateway`, linking, Telegram login, the Telegram copy of notifications) is part of the one image and
needs no route of its own (it is under `/api`). The **bot's code** (`telegram-bot/`, a relay) runs on Telegram Serverless and is deployed by its
own workflow, `.github/workflows/deploy-bot.yml` (every push to `main` that touches `telegram-bot/`, after the whole CI
workflow, and by hand; skipped, not failed, until the repository variable `TELEGRAM_BOT_DEPLOY` is `true`), which uses a
`TGCLOUD_TOKEN` secret in a GitHub environment named `telegram-bot` and holds no other credential (the gateway secret is put
into the bot's own storage by an operator, once, and never passes through GitHub). `telegram-bot/README.md` and
`telegram-bot/AGENTS.md` are the authority on the bot and its workflow, and this file does not describe them further.
`deploy.yml` ignores `telegram-bot/**`. The Cloud Run pipeline and `release.sh` know nothing of the bot, and Terraform
never touches it; the Cloud Run Deploy workflow still holds no secret. **Option B** has no bot code and nothing to
deploy to Telegram: Telegram posts to `POST /api/telegram/webhook` on the web service (also part of the one image, under
`/api`, both slash forms, no redirect), checked against the secret token it sends in `X-Telegram-Bot-Api-Secret-Token`,
and the **web service sends the replies** through the Bot API, so it holds the bot token (the price the owner accepted;
it is off by default). Terraform only decides which secrets the web service is given (`telegram_webhook_enabled`, below);
it never registers the webhook, because it never holds the values. The operator does that from their own side with
`python manage.py telegram_webhook set | info | delete` (their machine or a one-off container with the token, the
webhook secret and `PUBLIC_BASE_URL` in its environment), which is **deliberately not a Cloud Run job**: a job
execution records its arguments and variables, and no job is given a webhook secret.

What Terraform does for it, and what a change here must keep:

- **Four plain inputs for every workload** (`plain_env`, so the web service and both jobs): `telegram_enabled` (always
  passed, as `TELEGRAM_ENABLED=false` by default, so "off" is stated and not assumed), `telegram_bot_username`,
  `telegram_oidc_client_id` (blank ones are dropped) and `telegram_rate_limit_per_minute` (default 30). The bot's
  username rule in `variables.tf` is `_TELEGRAM_USERNAME` of `backend/config/settings.py` word for word (the application
  refuses to start on a username it dislikes, so a plan that accepted one would make a revision that never becomes
  ready): `test_deploy_contract.py` compares the two, so change both. `telegram_enabled = true` needs a username.
- **Six secrets, each given only to the workloads that read it** (`secrets.tf`): `TELEGRAM_GATEWAY_SECRET`,
  `TELEGRAM_GATEWAY_SECRET_PREVIOUS` and `TELEGRAM_OIDC_CLIENT_SECRET` go to the **web service** only (the gateway
  secret is the proof that an update came from Telegram, so no job holds it), `TELEGRAM_BOT_TOKEN` to the **worker job**
  always (it pushes the notifications) and to the web service **only with `telegram_webhook_enabled`**, and
  `TELEGRAM_WEBHOOK_SECRET` and `TELEGRAM_WEBHOOK_SECRET_PREVIOUS` (the webhook's equivalents of the gateway pair) to
  the web service only, and only with that switch. So by default the internet-facing service holds no token that can
  send as the bot, and with the switch it holds exactly those three more; **no job ever holds a webhook secret**.
  `telegram_webhook_enabled` (default `false`) needs `telegram_enabled = true` (a validation on the variable, as for the
  bot's username) and is not an environment variable of the application: it only picks the web service's list. The two
  webhook containers and their placeholders exist in both modes. `jobs_secrets` (the account's grants) is the union
  of the two jobs' lists as before. The contract test reads the code for who uses each (`settings.TELEGRAM_BOT_TOKEN`
  is read only by `apps/telegram/botapi.py`; the gateway and login secrets are read only by `gateway.py` and `oidc.py`).
- **One placeholder switch for the six** (`telegram_secret_placeholder`, a `for_each` over every `TELEGRAM_` entry of
  `local.secrets`, so a seventh one cannot be left without a version). It differs from the SMTP and Microsoft switches on
  purpose: the version is `deletion_policy = "ABANDON"`, so turning the switch off never deletes it. Those two switches mean "the
  real value is version 2, so drop the placeholder"; here the login client secret may never get a real value (login is
  optional), the webhook secrets hold nothing while the bot runs on Serverless and the previous secrets hold nothing
  outside a rotation, and a secret whose only version is deleted
  stops the web service starting. `plan.tftest.hcl` asserts the policy, the exact placeholder text and the switch.
  The text is `placeholder-not-a-secret-...`: `settings.py` reads anything starting so as "not set", so the public
  placeholder is never a credential (a known gateway secret would be an open gateway).
- **Three outputs for the addresses** (`telegram_login_redirect_uri` for @BotFather's Allowed URL,
  `telegram_gateway_url` for the bot's configure task, `telegram_webhook_url` for `telegram_webhook set`), all from
  `public_base_url`; the `secret_ids` output names all ten secrets, the two webhook ones included.
- **The kill switch** is `telegram_enabled = false`, apply, **deploy**: the gateway and Telegram login answer `404`, nothing
  is queued or sent, links stay. The worker job takes a Terraform change at its next execution; the web service only
  with the deploy (it is a changed setting, so a revision that takes no traffic until then). In webhook mode the site
answers an update with an "off" line (at most once a minute per chat) and Telegram keeps posting; `telegram_webhook
delete` stops that.

Gotchas: a secret value added by hand creates no revision, so the revision that serves must have been created **after**
it (the guide's section 6 check); a job execution reads `latest` on every run, so the bot token needs no deploy for the
worker, but **with `telegram_webhook_enabled` the web service holds it too and needs one**.
Telegram answers a revoked token with `401` (or `404`), which the outbox treats as a setup problem: the message waits without
spending an attempt (tried again every five minutes) and the worker logs an ERROR, so a new secret version loses nothing. A leaked gateway secret is rotated **without** an overlap (the old value must not be
left in `_PREVIOUS`); the overlap is for planned rotations only; the webhook secret is rotated like the gateway secret,
with one extra step (`telegram_webhook set` again, from the operator's side, so that Telegram sends the new value). All
of it is untried against Telegram and Google Cloud.

**One upgrade had a short window in which writes fail, and the migration rule exists so that none does again.**
`migrate` runs while the old `api` and `worker` are still up, and the release that added `audit_auditentry.via`
made it `NOT NULL` with no database default, so the old code could not insert an audit entry until it was
replaced. Nothing was deployed then, so it is history (`deploy/gcp/README.md`, "Migrations and the previous
revision", says what it means for a rollback across those two migrations); every later migration is held to the
rule in `backend/AGENTS.md` (a new `NOT NULL` column needs a `db_default`).

## CI and Dependabot

- CI (`.github/workflows/ci.yml`) is the quality gate and is **reusable**: it runs on `pull_request`, by hand
  (`workflow_dispatch`) and as the first job of the Deploy workflow (`workflow_call`), and **not** on `push`
  (`deploy.yml` tests a push to main and then deploys it, so main is not tested twice). It needs no secrets, so
  callers pass none and nothing uses `secrets: inherit`. Its concurrency group is
  `ci-${{ github.workflow }}-${{ github.ref }}` (`github.workflow` is the **caller's** name in a reusable
  workflow), so a newer push cancels the older run's CI and the Deploy workflow's own group never collides with
  it. Every job has a `timeout-minutes` and every checkout has `persist-credentials: false` (nothing here
  pushes). Jobs:
  - `backend`: lint, format, migrations, schema, tests (on PostgreSQL, in parallel: `pytest -n auto`, pytest-xdist,
    one worker and one test database per CPU); `frontend`: type-check, lint, format,
    tests, build; `contract`: regenerated API types must equal the committed file; `docker`: the Compose file
    parses and the development images build. The jobs that need a database (`backend`, `contract`, `image`) start
    the **`db` service of `compose.yaml`** with `docker compose up --detach --wait db` (its healthcheck is what
    `--wait` waits for; `backend` starts it without `--wait` first and waits just before the steps that need it,
    so it becomes healthy while uv installs and ruff runs) rather than a `services:` container, so the PostgreSQL
    version has one home that Dependabot updates (section 6 of the root `AGENTS.md`, "Tool versions"); `DATABASE_URL` is `postgres://tracker:tracker@127.0.0.1:5432/
    tracker`, which is what that service publishes, and a test compares the two.
  - `image`: builds the Cloud Run image (`docker/build-push-action`, GitHub Actions layer cache scoped
    `cloud-run-image`, shared with the Deploy workflow, `provenance: false` so it is one plain image), runs the
    migrate job's command and then the web service as Cloud Run runs it (`--read-only --tmpfs /tmp --user 10001
    --memory 1g`, `PORT=8080`, `--network host` to that PostgreSQL), and runs
    `deploy/gcp/smoke.sh` against it (`SMOKE_ALSO_HEALTHZ=1`: this target is not behind Cloud Run's front end).
  - `infrastructure`: `terraform fmt -check -recursive`, `init -backend=false -lockfile=readonly` (a provider
    bump that did not update `.terraform.lock.hcl` fails), `validate` and `test`, with `hashicorp/setup-terraform`
    on the tag that `image.sh --tag terraform` reads from `.github/ci-tools/Dockerfile`, the same Terraform as the
    image the commands in section 6 of the root `AGENTS.md` run (neither a workflow nor a guide types a version).
  - `actionlint`: the actionlint image from `.github/ci-tools/Dockerfile` (which bundles shellcheck, so the shell
    inside `run:` is checked and `${{ }}` holding untrusted text is flagged). It checks `uses:` inputs only for the
    actions it already knows, **not** for the newest majors, so verify an input against the action's
    `action.yml` yourself when you add one.
  - `bot`: the Telegram relay's own tests (`npm ci --ignore-scripts`, then `npm test`, which is `node --test`, on Node 24) in
    `telegram-bot/`. `deploy-bot.yml` (below, and `telegram-bot/AGENTS.md`) calls this whole workflow before it deploys the bot.
  - `shell`: shellcheck (the image from `.github/ci-tools/Dockerfile`, default severity) over
    `.github/ci-tools/*.sh`, `deploy/*.sh`, `deploy/gcp/*.sh`, `deploy/gcp/tests/*.sh` and the fake
    `deploy/gcp/tests/bin/gcloud`, then `deploy/gcp/tests/release.test.sh`. A new script elsewhere is not covered
    until it is added to that list.

  Run the equivalent locally before committing (section 6 of the root `AGENTS.md` lists the commands). Two repository-wide checks run
  with the backend tests and need the whole repository (skipped in the dev `api` container): `test_tool_pins.py`
  (section 6 of the root `AGENTS.md`, "Tool versions") and `apps/core/tests/test_documented_commands.py`, which reads the Markdown, shell
  scripts and workflows and fails on a `docker` command line with a path in it kept in a variable (it is split at
  every space) or a working-directory expansion (`PWD`, or `pwd` in a command substitution) outside double quotes:
  the repository's own path has a space.
- Dependabot (`.github/dependabot.yml`, validated against SchemaStore's `dependabot-2.0` schema): eight update
  blocks, each weekly (Monday, 07:00 Singapore time) and grouped into one pull request with a small open-PR
  limit: `github-actions` (`/`), `docker` (`/backend`, `/frontend`, `/deploy/gcp`: the application Dockerfiles),
  a second `docker` block for `/.github/ci-tools` (the tool versions, section 6 of the root `AGENTS.md` "Tool versions": its own pull
  request, so a Terraform or linter release is judged apart from a base image), `docker-compose` (`/`),
  `terraform` (`/deploy/gcp/terraform`), `npm` (`/frontend`, minor and patch grouped, TypeScript major **and**
  minor ignored because of the `~5.9` pin), a second `npm` block for `/telegram-bot` (the `@tgcloud/cli`, patch updates grouped;
  it is below 1.0 and CI cannot run it, so a minor or major arrives as its own pull request) and `uv` (`/backend`, minor and patch
  grouped). Commit messages use
  the repository's Conventional Commits (`ci(deps):`, `build(docker):`, `build(deploy):`, `build(deps):`). CI runs
  on every Dependabot pull request; nothing merges itself. The schema check only proves the file is well-formed,
  and `test_tool_pins.py` proves it names every directory with a Dockerfile and the Compose file: **Dependabot
  itself cannot be run outside GitHub**. What it reads was checked against its documentation and its published
  source (dependabot-core: the `docker` ecosystem parses `FROM image:tag [@sha256:digest] [AS name]` lines and
  does not parse `COPY --from=`; the `docker-compose` ecosystem matches `compose.yaml` by
  name; the `github-actions` ecosystem skips `docker://` references), but whether it reads the literal
  `tag@sha256:digest` `FROM` lines of `deploy/gcp/Dockerfile`, the new tool file, the Terraform lock file (with all
  five platforms' hashes) and `uv.lock` as hoped is unverified; a pull request that breaks CI is how it will show.

## Gotchas

- **A pool's connections are counted in full, and only the web service may have one.** Turning on
  `database_pool_size` does not lower the budget unless it is below `gunicorn_threads`; a value above the threads is
  counted as the threads. Never put `DB_POOL_MAX_SIZE` in `plain_env` (the migrate and worker jobs would get a pool of
  threads for nothing), and never size by what the pool "usually" holds: a stopped revision's instance keeps what it had.
- **Do not probe a path that ends in `z` through Cloud Run.** The documentation reserves "some paths ending
  with `z`" and tells you to avoid all of them; forum reports show its front end answering `/healthz` itself with
  a 404 that never reaches the container. Use `/api/health` (same view) for anything that goes through it.
- **The Cloud Run image has a read-only job.** Anything that writes (a cache, a `.pyc`, a lock file, a socket)
  belongs under `/tmp`, which is memory; `PYTHONDONTWRITEBYTECODE=1`, `HOME=/tmp` and
  `control_socket_disable` exist for that reason. A new feature that writes to disk must say where, or it
  fails only on Cloud Run. `/app` is root-owned and unwritable on purpose.
- **Two `.dockerignore` files apply to different builds.** The repository root's belongs to
  `deploy/gcp/Dockerfile` (context `.`); `backend/.dockerignore` and `frontend/.dockerignore` belong to the
  Compose builds (context `./backend`, `./frontend`). A file in `backend/` that the Cloud Run image should not
  carry (`schema.yml`, every `tests/` directory and `conftest.py`, the Dockerfile) is excluded from the root one;
  a file the Cloud Run image needs must not be. The tests are left out of the Cloud Run image on purpose (nothing
  imports them, and helpers that make users and access keys do not belong in a container that serves the
  internet), but `backend/.dockerignore` keeps them: the Compose `dev` target is built from the same directory
  and runs `pytest`. If a module outside a `tests/` directory ever imports from one, the image fails at
  start-up (the CI image job catches that), so keep shared helpers out of `tests/`.
- **The smoke test's candidate URL has its own host name.** A Cloud Run tag URL
  (`https://candidate---SERVICE-PROJECTNUMBER.REGION.run.app`) is not the service's usual one, and Django answers
  a `Host` that is not in `ALLOWED_HOSTS` with `400` before anything else, so every smoke check but the health
  check (see the next item) fails there. Terraform therefore lists the exact names (`locals.tf`: the public
  address, the run.app address and the tag's address, not a wildcard such as `.run.app`), which is why
  `GCP_CANDIDATE_TAG` must equal Terraform's `candidate_tag` (a local in `settings.tf`), and a tag or service name long
  enough to break the 63-character DNS label has no such address (`candidate` and the 20-character limit on `name`
  keep it at 45). **`gcloud` reports the other, hashed form** (`NAME-HASH-XX.a.run.app`) in `status.url` and in
  each tag's `url`: the first real deploy (15 Dec 2026) failed its candidate smoke test with a `400` because of
  it. The project-number address is listed in the `run.googleapis.com/urls` annotation, so `release.sh`
  (`prefer_name_based`) tests that form, `TAG---` plus it for the candidate, and falls back to the reported
  address only when the annotation is missing. The fake `gcloud` answers with the hashed form too.
- **The probe paths answer whatever `Host` they are sent; nothing else does.** `HealthCheckMiddleware`
  (`apps/core/middleware.py`, straight after WhiteNoise) answers `/healthz` and `/api/health` (the process is up
  and the database answers) and `/api/live` (the process answers; **no database**) before `CommonMiddleware` reads
  the `Host`. Cloud Run does not document the `Host` of its startup and liveness probes, and an address and port
  such as `169.254.8.129:8080` would be a Django `400` on a healthy instance: the startup probe would keep the
  revision from ever being ready, and a liveness probe on any other path (it used to be `/`, the SPA shell, which
  does check the `Host`) would have Cloud Run restart a healthy instance every two minutes. The Terraform probes
  therefore ask `/api/health` (startup) and `/api/live` (liveness) and carry no `Host` override (it is not
  documented as supported either), and `plan.tftest.hcl` asserts both. The liveness probe must not touch the
  database, or an outage would restart every healthy instance at once. Do not add another exempt path without the
  same reasoning, and do not move the middleware below `CommonMiddleware`: `test_health.py` fails both ways.
- **`terraform test` reads `terraform.tfvars` from the module directory.** An operator's own file (a different
  `name`, a database instance name, a domain) makes assertions about the defaults fail with values that look like
  a bug in the module. CI has no such file; locally, move it aside for the run
  (`mv terraform.tfvars ../tfvars.hold; tf test; mv ../tfvars.hold terraform.tfvars`).
- **Terraform reads `ignore_changes` as "the pipeline owns this".** What is ignored is listed in "Deployment", above (and
  `deploy/gcp/terraform/cloud_run.tf`). Anything else changed with `gcloud` (the environment, memory, a job
  command, `--revision-suffix`) is reverted, or shown as drift, by the next `terraform apply`, silently. Change
  those in Terraform.
- **A secret reference needs a version, and Terraform has to supply the first.** Cloud Run does not start a
  revision whose secret has no versions, so the Microsoft sign-in certificate (a value only the operator has) gets
  a placeholder version 1 (`microsoft_certificate_placeholder`) until the real one is added by hand; turn the
  placeholder off afterwards and never before the real value exists. (The SMTP password is the same with
  `smtp_secret_placeholder`. The six Telegram secrets share one switch, `telegram_secret_placeholder`, whose versions are
  abandoned and not deleted when it is turned off, so it is never wrong to turn it off: see "The Telegram bot", above.)
- **`terraform test` mocks Google, so it proves the module and not the deployment.** The files in
  `deploy/gcp/terraform/tests/` run `terraform plan` against `mock_provider`s: they check the derived settings and
  that each precondition and validation refuses what it should (the connection budget is tested at its exact
  limit: 100 of 100 connections passes and 102 is refused, with and without a pool, and a budget that fits
  one revision but not two is refused), and nothing about what Google accepts. A shared-core database
  tier makes every plan fail in a test unless it expects the warning (`check.database_tier_is_not_shared_core`),
  because a failed `check` block counts as a failure there; the tests use a dedicated-core tier, and write the
  service's size out (2 workers x 4 threads x 2 instances, which that tier carries), except
  `defaults.tftest.hcl`, which plans the module with only its required settings (db-f1-micro, 1 x 2 x 3
  instances, PostgreSQL 18, 24 of the 25 connections) and expects the warning. The same goes for a missing repository ID
  (`check.workload_identity_pins_the_repository_id`): every test file sets one, and one run expects the warning.
  `tests/workload_identity_ids.tftest.hcl` gives the pool ID a run per rule (the reserved `gcp-` prefix,
  3 and 33 characters, upper case, a hyphen at either end, an underscore, and the IDs that must plan).
  **A fixed setting cannot be overridden in a test**, so `defaults.tftest.hcl` (`the_fixed_settings_reach_the_resources`)
  asserts what each reaches in the plan instead: a change to a local in `settings.tf` is a change to that test.
- **A data source that waits for `google_project_service` is unknown at plan time.** `data.google_project.this`
  has no `depends_on` on purpose: the project number feeds every address, `ALLOWED_HOSTS` entry and check, and
  the first plan would otherwise leave them all unknown. `cloudresourcemanager` is switched on by hand in the
  bootstrap step instead.
- **`--no-traffic` is what keeps the old revision serving, and it has a second effect.** `gcloud run services
  update --no-traffic` creates the revision without sending it traffic, but where the service's traffic
  followed "latest" it first pins 100% to the current revision (so the new one is not handed the traffic).
  `release.sh` compares what serves before and after the update and puts traffic back if they differ, because
  a deploy that quietly went live is the one failure the smoke test cannot catch. The tagged address (`--tag`)
  is how the candidate is reached; its presence in `status.traffic[]` is what proves the tag has an address,
  and the address tested is the project-number form (previous item).
- **A repository variable, not an environment variable, switches the deploy off.** `vars.GCP_PROJECT_ID` in a job
  `if:` is the repository's (a variable defined on the `production` environment is not visible before the job
  has chosen its environment), which is why Terraform's output is for repository variables. An unset one reads as
  an empty string, so the test is `!= ''`.
- **In a reusable workflow, `github.workflow` is the caller's name.** CI's concurrency group is
  `ci-${{ github.workflow }}-${{ github.ref }}`, so under Deploy it is `ci-Deploy-refs/heads/main` and for a
  pull request `ci-CI-refs/pull/N/merge`. A group named only after the ref would be shared with the caller's own
  group and could cancel it or wait for it. Never give the called workflow the `deploy-production` group.
- **actionlint checks `with:` keys only for the actions it has bundled.** For `@v3` and `@v7` of the actions used
  here it did flag an invented input in a trial, but an action or major it has not learnt is passed unchecked.
  When you add or bump an action, read its `action.yml` (`git ls-remote --tags` for the tag, then the file)
  rather than trust a green lint; this was done for every action in the two workflows.
- **A shell function with a prefix assignment is not portable.** `VAR=x func` leaves `VAR` set afterwards in
  `dash` and not in `bash` (POSIX leaves it unspecified for functions). `release.test.sh` therefore exports its
  settings explicitly in `run_release`; keep it that way, and run it under `dash` (Debian's and Ubuntu's `sh`,
  which is what the Actions runner uses) as well as busybox `ash` (Alpine).
- **The fake `gcloud` is a model, and models drift.** `deploy/gcp/tests/bin/gcloud` can pass while the real tool
  differs. If a deploy ever behaves unexpectedly, fix the fake to match what really happened and add the case to
  `release.test.sh`.
