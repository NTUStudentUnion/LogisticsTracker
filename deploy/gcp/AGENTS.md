# Deployment (`deploy/`, `.github/`)

How the system is deployed and checked: the Compose production stack (Caddy, backups, the `deploy/` directory), the Cloud Run image, Terraform, the release script, the Deploy workflow, and the CI and Dependabot configuration. The operations guide for people is `deploy/gcp/README.md` (Google Cloud) and `deploy/README.md` (Compose). The commands for checking these locally are in the root `AGENTS.md`, section 6.

## Deployment

`compose.prod.yaml` plus `deploy/README.md` (TLS, Entra app registration for sign-in and Graph mail,
first admin, the tested break-glass route, backups, upgrades, troubleshooting). Only Caddy is
published. Compose refuses to start without `SECRET_KEY`, `POSTGRES_PASSWORD`, `PUBLIC_BASE_URL`
and `ALLOWED_HOSTS`; production refuses the development `SECRET_KEY`. Cookies are HTTPS-only
(`SECURE_COOKIES`) and the Django admin is off (`ENABLE_ADMIN`) unless set. Back up with
`deploy/backup.sh`; restore with `deploy/restore.sh <file> --yes`.

**The Cloud Run image** (`deploy/gcp/Dockerfile`, built from the repository root) is a second way to run
the same code, not a replacement for the Compose stack: one container with Django (gunicorn, `gunicorn.conf.py`)
serving the API and the built SPA, so there is no Caddy. Stages: `web` (`yarn build`, then
`precompress.mjs`), `python-base` (the digest-pinned python 3.13-slim that `venv` and `runtime` both start from),
`uv` (the version-pinned uv image, a stage so Dependabot can read it), `venv`
(`uv sync --frozen --no-dev`), `runtime` (uid 10001, `HOME=/tmp`,
`PORT=8080`, `SPA_DIST_DIR=/app/spa`, `collectstatic` and `compileall` done at build, `/app` owned by root so
nothing can be written there). It writes **only to `/tmp`** and was run with `--read-only --tmpfs /tmp`. It has
no `/data/media`: photos go to Cloud Storage (`MEDIA_BACKEND=gcs`), and with `filesystem` left on by mistake an
upload fails with `Permission denied` instead of filling memory that Cloud Run throws away. Its `HEALTHCHECK`
(Docker only; Cloud Run uses its own probes) asks `/api/health`. Cloud Run reserves some URL paths that end in
`z`, so anything probed through its front end (probes, `smoke.sh`) uses `/api/health`; `/healthz` stays for
Docker, Compose and Caddy. Cloud Run's startup probe asks `/api/health` (the database must answer before a
revision takes traffic) and its liveness probe `/api/live` (no database, so an outage does not restart every
instance); both are answered whatever `Host` the probe sends (see Gotchas, below).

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
is queued": the runtime account holds `roles/run.invoker` on that one job and `WORKER_TRIGGER_JOB` names it), in
which case the scheduled pass is only the safety net and `worker_schedule` can be `*/15 * * * *`. The code guarantees three things
(`backend/apps/notifications/AGENTS.md`): the execution **fails** (exit status 1) when a scheduled job or the delivery step raised; passes
may **overlap** (one that runs past the next minute, or a retried task) without sending a message or running a
job twice, and without one waiting for another; and SIGTERM ends the pass after the job or message in hand.
A pass is normally short (the due jobs and at most 50 emails, about a second each), so a task timeout of a few
minutes is enough; a mail server that hangs costs up to 20 seconds a message (the Graph request's timeout), and
a pass that the timeout cuts off is harmless: it stops after the item in hand and the next pass does the rest.
Retries add little: the next pass starts within a minute, and a job that failed counts as having had its
turn, so `max_retries` of 0 is reasonable. Each running pass holds one database connection (the "2 (jobs)" in
the connection budget in `docs/decisions.md`); overlapping passes each add one while they last.

**The Google Cloud infrastructure** is `deploy/gcp/terraform/` (module documentation, IAM table and bootstrap in
its `README.md`; commands in section 6 of the root `AGENTS.md`). One apply creates: Artifact Registry; Cloud SQL for PostgreSQL 18
(Enterprise edition, public IPv4 with **no** authorised networks, so a Cloud SQL connector is the only way in);
the private photo bucket (uniform access, public access prevention enforced, versioned, noncurrent versions
erased after 30 days); four secrets (`SECRET_KEY` and the database password generated by Terraform, the
Microsoft client secret and the SMTP password empty containers filled by hand, each with a placeholder first
version so a revision can start); the runtime, deployer and scheduler service accounts; a Workload Identity pool and provider for GitHub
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
  `traffic`, so an apply never reverts a deploy or a rollback. So the pipeline must change **nothing else** on
  them (no `--memory`, `--set-env-vars`, `--command`): Terraform would revert it at its next apply. A setting
  changed in Terraform creates a revision that takes no traffic until the Deploy workflow next runs.
- The jobs' commands are Terraform's: `migrate` is `sh -c "python manage.py migrate --noinput && python manage.py
  seed_defaults"`, `worker` is `python manage.py run_worker --once`; the pipeline only updates their image.
- The deploy job must run on `main` and declare `environment: production` with `permissions: id-token: write`:
  the provider's attribute condition requires the branch and the environment (each can be turned off with a
  variable), and the deployer holds `roles/run.developer` on the service and the two jobs, Artifact Registry
  writer on the repository and `serviceAccountUser` on the runtime account, and nothing else.
- Until the first deploy replaces the placeholder image the worker job cannot run, so its Scheduler executions
  fail every minute (`worker_schedule_enabled = false` silences it).

**The release script** (`deploy/gcp/release.sh IMAGE`) is the whole rollout of one image, as a script and not as
workflow steps so that its control flow can be tested and an operator can run it. It reads the settings from the
`GCP_*` variables (the names Terraform's output uses) and needs `gcloud`, `jq` and `curl`. In order: (1) read the
service and note which revisions serve; (2) `gcloud run jobs update` the `migrate` job to the image and
`gcloud run jobs execute --wait` it (a failure ends the run before any revision exists); (3) `gcloud run services
update --image IMAGE --no-traffic --tag CANDIDATE`, then read the tag's revision and address from
`status.traffic[]` of `gcloud run services describe --format=json` (never built by hand) and check that traffic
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

`paths-ignore` for `**.md`, `docs/**` and `.github/dependabot.yml` means a push that touches **only** those
starts no workflow at all (no CI and no deploy); a push that touches anything else deploys, `deploy/gcp/**` and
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
  placeholder image; the repository variables; the Entra redirect URI and the client secret into Secret
  Manager; a second apply (Microsoft IDs, `initial_admin_email`, `microsoft_secret_placeholder = false`); the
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
  days) on top of Cloud Storage's soft delete. `deploy/backup.sh` and `restore.sh` are Compose-only. The database
  and the photos are separate, so restoring one can leave the other out of step, as on Compose.

**Backup and restore** cover the database **and** the photo volume in one archive,
`logistics-YYYYMMDD-HHMMSS.tar.gz`, holding `database.sql` (a `pg_dump`) and `media/`. Both scripts
read and write the volume through a throwaway `docker compose run --rm --no-deps -T api sh -c ...`
container (so it works with the API stopped, runs as uid 10001 so restored files have the right
owner, and takes the path from the container's `MEDIA_ROOT`, never a literal). The database is
dumped before the photos are copied and the two are not one snapshot, so a change during the backup can
leave them out of step: an upload is at worst an orphan file (for `prune_item_images`), but a *delete*
can leave a row whose file is missing (after a restore that photo is listed and will not load; delete it
and upload it again). Run backups when nobody is editing (the documented cron entry is 02:00). The
script sets `umask 077`, so the archive (database plus every private photo) is mode `0600` in a `0700`
directory; it extracts the photo copy with `tar -p` so the photos keep their own modes. An existing
backup directory keeps its old mode (`chmod 700` it once), and copying the archive off the host needs
the same user or `sudo`. `restore.sh` unpacks and checks the backup **before** stopping anything, then
restores the database, empties and refills the volume (photos added since are removed), and starts
the stack; it still refuses without `--yes`. An old database-only `.sql.gz` is still accepted and
leaves the volume alone. With `MEDIA_BACKEND=gcs` a backup holds the database only (the bucket needs
its own versioning or copies). Round trip verified against a real production stack (upload through
the service layer, `backup.sh`, delete the row and its files, add a later photo, `restore.sh --yes`):
the rows and every file came back byte for byte, the later photo and a stray file were gone, files
were owned by uid 10001, and the file endpoint served them through Caddy (200, matching SHA-256,
`304` on `If-None-Match`).

Photo storage is set by `MEDIA_BACKEND` (`filesystem` by default; or `gcs` with `GS_BUCKET_NAME`),
passed through by both Compose files and documented in `.env.example`. With the filesystem backend
the files are on the named volume `media`, mounted at `/data/media` in `api` only, where the
Compose file sets `MEDIA_ROOT` (it is not read from `.env`). The prod image runs as uid 10001 and its
Dockerfile creates `/data/media` owned by that user: Docker gives a **new** named volume the
ownership of the image's directory, so the volume is writable with no setup. A volume that already
exists, or a bind-mounted host directory, keeps its own owner and needs `chown -R 10001:10001`.
With `gcs` the bucket must be private (public access prevention on) and the service account (ADC;
no key in the environment) needs object read, write and delete on it.

Caddy limits request bodies to 1 MB, except the photo upload path, which gets 12 MB (the 10 MB
photo plus its multipart envelope). The API enforces the exact 10 MB itself. Verified against a real
production stack: 2 MB of JSON to `/api/v1/loans/` and to `images/reorder/` and a 13 MB upload get
Caddy's `413`; a 2 MB and a 4 MB upload reach the API; an 11.5 MB upload reaches the API, which
refuses it with its own `413 file_too_large`.

**The MCP endpoint (`/api/mcp`)** is part of the `api` service and needs nothing else (`deploy/README.md`,
section 7, is the operator's guide). It needs no route of its own in Caddy: it is under the existing `/api/*`
proxy, Caddy passes `Authorization` through, and Caddy's 1 MB body limit applies to it as to any non-upload
route (the view enforces its own 1 MiB as well). The OAuth discovery documents
(`/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server`, with anything beneath
them) are in the `@backend` matcher and go to Django. Caddy answers every **other** path an OAuth-minded MCP
client probes by default (`/.well-known/oauth-*`, `/.well-known/openid-configuration*`, and `/authorize`,
`/token` and `/register` **with anything beneath them**: `/token/x` too, `/tokens` not) with a plain `404`,
because this server's own endpoints live elsewhere (`/oauth/authorize` is a SPA route and the rest are under
`/api/oauth/`) and the single-page-app fallback would otherwise answer each probe with `index.html` and a
`200` (the Vite dev server and Django's SPA middleware do the same, see `backend/apps/core/AGENTS.md`, so the development address
and Cloud Run behave like production). `@noOAuth` is a block (`path ...` and `not path <the two documents>`)
so that no path is ever claimed by both `handle`s, and a test parses it. The OAuth endpoints themselves are
under `/api/*`, so they need no route of their own. All of it was checked through the repository's
`Caddyfile` in a throwaway `caddy:2-alpine` container on the Compose network: a signed call, the
trailing-slash path (no redirect), a `405` for `GET`, Caddy's own `413` for 1.5 MB, a chunked body reaching
the view as `411`. The OAuth paths were checked the same way, in front of a stand-in upstream, **before and after**
widening the matcher: `/token/`, `/token/x`, `/register/x`, `/authorize/x/y`, `/Token/x` and `/%74oken/x` were the
shell with a `200` and are now `404` (as are `POST` and `HEAD`), while `/tokens`, `/authorized`, `/registers`,
`/tokenize`, `/loans/token` and the app's own routes are still the shell, and `/api/...` (also `/api/token/x`),
`/healthz` and `/static/...` are still proxied.

`compose.prod.yaml` (and `compose.yaml`) pass `MCP_ENABLED` and `MCP_RATE_LIMIT_PER_MINUTE` through, and
`.env.example` documents them (on Cloud Run they are Terraform's `mcp_enabled` and `mcp_rate_limit_per_minute`,
and take effect with the next deploy). They are read when `api` starts, so on Compose a change needs the container
**recreated** (`docker compose -f compose.prod.yaml up -d`); `restart` keeps its old environment. Ways to cut
access, from narrow to wide:

1. **One key or one connection:** its owner revokes the key, or disconnects the assistant, on their Profile
   page (immediate). A disconnect also revokes the assistant's access tokens at once.
2. **All of a person's keys and connections:** deactivate the user (immediate, and it also ends their
   sign-in). This is **reversible**: reactivating them revives every key and connection that has not expired
   or been revoked. For a connection that has leaked, an operator can run `oauth.disconnect(connection,
   connection.user)` from a shell on the `api` container (the same call the Profile page makes; the audit entry
   names the owner as the one who disconnected it). An administrator
   cannot revoke another person's key in the app (revoking is the owner's act, see `backend/apps/accounts/AGENTS.md`), so for a key
   that has leaked, revoke first: an operator can run `services.revoke_token(token, token.user)` from a
   shell on the `api` container (`deploy/README.md` has the loop by owner, and a recipe for when only the
   key string is known: it hashes the key typed at a hidden `getpass` prompt with `tokens.hash_token` and
   looks the row up by `token_hash`, in an interactive shell so the key is never on a command line; the
   audit entry names the owner as the revoker).
3. **Everything:** `MCP_ENABLED=false` (the endpoint **and the OAuth protocol endpoints** answer `404`; keys
   and connections stay valid and work again when it is switched back; the web app, the consent API and the
   Profile page are unaffected, so a person can still disconnect).

The rate limit is per gunicorn worker, see "What the HTTP view does". Whether a key is valid is stored in the
database, so restoring a backup restores the keys as they were then: a key revoked after the backup was taken
works again. On Cloud Run an operator revokes a leaked key with a job execution that runs the same
`services.revoke_token(...)` call (`deploy/gcp/README.md`, section 8). `api` logs one INFO line per tool call
(tool name, the key's id, write or not, failed or not) and never an argument, a result or a key.

**One upgrade had a short window in which writes fail, and the migration rule exists so that none does again.**
`migrate` runs while the old `api` and `worker` are still up, and the release that added `audit_auditentry.via`
made it `NOT NULL` with no database default, so the old code could not insert an audit entry until it was
replaced (`deploy/README.md` section 5 says to stop `api` and `worker` first if that matters on Compose, and to
roll back that one by restoring the backup). Nothing was deployed then, so it is history; every later migration
is held to the rule in `backend/AGENTS.md` (a new `NOT NULL` column needs a `db_default`), on Compose and on Cloud Run
alike.

## CI and Dependabot

- CI (`.github/workflows/ci.yml`) is the quality gate and is **reusable**: it runs on `pull_request`, by hand
  (`workflow_dispatch`) and as the first job of the Deploy workflow (`workflow_call`), and **not** on `push`
  (`deploy.yml` tests a push to main and then deploys it, so main is not tested twice). It needs no secrets, so
  callers pass none and nothing uses `secrets: inherit`. Its concurrency group is
  `ci-${{ github.workflow }}-${{ github.ref }}` (`github.workflow` is the **caller's** name in a reusable
  workflow), so a newer push cancels the older run's CI and the Deploy workflow's own group never collides with
  it. Every job has a `timeout-minutes` and every checkout has `persist-credentials: false` (nothing here
  pushes). Jobs:
  - `backend`: lint, format, migrations, schema, tests (on PostgreSQL); `frontend`: type-check, lint, format,
    tests, build; `contract`: regenerated API types must equal the committed file; `docker`: both Compose files
    parse and the production images build. The jobs that need a database (`backend`, `contract`, `image`) start
    the **`db` service of `compose.yaml`** with `docker compose up --detach --wait db` (its healthcheck is what
    `--wait` waits for) rather than a `services:` container, so the PostgreSQL version has one home that
    Dependabot updates (section 6 of the root `AGENTS.md`, "Tool versions"); `DATABASE_URL` is `postgres://tracker:tracker@127.0.0.1:5432/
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
- Dependabot (`.github/dependabot.yml`, validated against SchemaStore's `dependabot-2.0` schema): seven update
  blocks, each weekly (Monday, 07:00 Singapore time) and grouped into one pull request with a small open-PR
  limit: `github-actions` (`/`), `docker` (`/backend`, `/frontend`, `/deploy/gcp`: the application Dockerfiles),
  a second `docker` block for `/.github/ci-tools` (the tool versions, section 6 of the root `AGENTS.md` "Tool versions": its own pull
  request, so a Terraform or linter release is judged apart from a base image), `docker-compose` (`/`),
  `terraform` (`/deploy/gcp/terraform`), `npm` (`/frontend`, minor and patch grouped, TypeScript major **and**
  minor ignored because of the `~5.9` pin) and `uv` (`/backend`, minor and patch grouped). Commit messages use
  the repository's Conventional Commits (`ci(deps):`, `build(docker):`, `build(deploy):`, `build(deps):`). CI runs
  on every Dependabot pull request; nothing merges itself. The schema check only proves the file is well-formed,
  and `test_tool_pins.py` proves it names every directory with a Dockerfile and the Compose files: **Dependabot
  itself cannot be run outside GitHub**. What it reads was checked against its documentation and its published
  source (dependabot-core: the `docker` ecosystem parses `FROM image:tag [@sha256:digest] [AS name]` lines and
  does not parse `COPY --from=`; the `docker-compose` ecosystem matches `compose.yaml` and `compose.prod.yaml` by
  name; the `github-actions` ecosystem skips `docker://` references), but whether it reads the literal
  `tag@sha256:digest` `FROM` lines of `deploy/gcp/Dockerfile`, the new tool file, the Terraform lock file (with all
  five platforms' hashes) and `uv.lock` as hoped is unverified; a pull request that breaks CI is how it will show.

## Gotchas

- **Caddy's body limits do not nest.** `request_body max_size` wraps the body reader, so a small
  site-wide limit plus a larger one inside a route still caps that route at the small one.
  `deploy/Caddyfile` therefore has two directives with exclusive matchers: 12 MB for the upload path
  (`POST /api/v1/items/<id>/images/`) and 1 MB for everything else. A new upload route needs its own
  matcher there, and any proxy in front of Caddy needs the same allowance. The limit is lazy: Caddy
  only trips when something reads past it, so a request the API rejects without reading the body (a
  `401`, say) is answered by the API, not by a `413`.
- **GNU tar reads `C:/...` as a remote host.** `tar -f C:/x.tar` fails with "Cannot connect to C"
  under Git Bash on Windows, so `deploy/backup.sh` and `restore.sh` pass archives through stdin and
  stdout (`tar -xf - < file`) instead of `-f <path>`. Keep it that way if you edit them, and test
  them with `MSYS_NO_PATHCONV=1` set so Git Bash does not rewrite `/data/...` arguments for docker.
- **File modes cannot be checked on Windows.** NTFS under Git Bash stores no POSIX modes, so a
  `backup.sh` archive made there looks `0644` and the photos inside show `0600`, whatever the script
  did. Test permission changes on a Linux filesystem: a container of the API image run as uid 10001
  (`docker run --user 10001 ... logistics-tracker-backend`) with a stand-in `docker` script on `PATH`
  that answers the `compose exec`/`run` calls is enough, and was how the `0600` archive, the `0700`
  directory and `tar -p` were checked.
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
  `GCP_CANDIDATE_TAG` must equal Terraform's `candidate_tag`, and a tag or service name long enough to break the
  63-character DNS label has no such address (a plan check refuses the tag). Whether `gcloud` reports that form
  for a tag rather than the hash form is documented but unverified (`deploy/gcp/README.md`, last section).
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
  revision whose secret has no versions, so the Microsoft client secret (a value only the operator has) gets
  a placeholder version 1 (`microsoft_secret_placeholder`) until the real one is added by hand; turn the
  placeholder off afterwards and never before the real value exists.
- **`terraform test` mocks Google, so it proves the module and not the deployment.** The files in
  `deploy/gcp/terraform/tests/` run `terraform plan` against `mock_provider`s: they check the derived settings and
  that each precondition and validation refuses what it should (the connection budget is tested at its exact
  limit: 100 of 100 connections passes and 102 is refused, and a budget that fits one revision but not two is
  refused), and nothing about what Google accepts. A shared-core database
  tier makes every plan fail in a test unless it expects the warning (`check.database_tier_is_not_shared_core`),
  because a failed `check` block counts as a failure there; the tests use a dedicated-core tier, and write the
  service's size out (2 workers x 4 threads x 2 instances, which that tier carries), except
  `defaults.tftest.hcl`, which plans the module with only its required settings (db-f1-micro, 1 x 2 x 3
  instances, PostgreSQL 18, 24 of the 25 connections) and expects the warning. The same goes for a missing repository ID
  (`check.workload_identity_pins_the_repository_id`): every test file sets one, and one run expects the warning.
  `tests/workload_identity_ids.tftest.hcl` gives the pool and provider IDs a run per rule (the reserved `gcp-` prefix,
  3 and 33 characters, upper case, a hyphen at either end, an underscore, and the IDs that must plan).
- **A data source that waits for `google_project_service` is unknown at plan time.** `data.google_project.this`
  has no `depends_on` on purpose: the project number feeds every address, `ALLOWED_HOSTS` entry and check, and
  the first plan would otherwise leave them all unknown. `cloudresourcemanager` is switched on by hand in the
  bootstrap step instead.
- **`--no-traffic` is what keeps the old revision serving, and it has a second effect.** `gcloud run services
  update --no-traffic` creates the revision without sending it traffic, but where the service's traffic
  followed "latest" it first pins 100% to the current revision (so the new one is not handed the traffic).
  `release.sh` compares what serves before and after the update and puts traffic back if they differ, because
  a deploy that quietly went live is the one failure the smoke test cannot catch. The tagged address (`--tag`)
  is how the candidate is reached; read it from `status.traffic[].url`, never build it by hand.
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
