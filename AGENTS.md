# AGENTS.md

Guidance for AI coding agents (and humans) working on **LogisticsTracker**, the internal
Logistics Tracker for the NTU Students' Union (NTUSU) Operations Support Committee.

> Keep the documentation current. When you change architecture, commands, conventions or the data
> model, update the relevant file (this one, or the nested `AGENTS.md` of the area you changed, listed
> in "Where the detail lives" below) in the same commit. Where a document repeats a fact that lives in
> code (tools, permission codes, email events, jobs, limits, the index below), a test compares the two:
> see "Documents that must equal the code" in `backend/apps/core/AGENTS.md`.

## Where the detail lives (read this first)

This file holds what every session needs: what the system is, the product decisions that are not to be
re-litigated, the tech stack, the layout, the Git workflow and the commands. The detail of each area sits
in a file beside the code it describes.

- **Before you work in a directory, read its nested `AGENTS.md`** (table below). Open it yourself; do not
  rely on your tool to load it. A file applies to everything beneath its directory.
- **Before you reverse or question a past design choice, open `docs/decisions.md`.** The owner's own
  decisions are in section 2 below.

| File | Holds | Read it when you |
|---|---|---|
| `backend/AGENTS.md` | The apps, layering, conventions (permissions, scoping, transactions, errors, audit, migration safety), data model, API conventions, permission codes, backend testing and gotchas | change anything under `backend/` |
| `backend/apps/accounts/AGENTS.md` | Access keys (personal access tokens) and the OAuth sign-in for assistants | touch access keys, OAuth or `apps/mcp/oauth_views.py` |
| `backend/apps/mcp/AGENTS.md` | The MCP endpoint: HTTP view, protocol, tool registry, every tool, how to add one, the worst case of a stolen key | touch `apps/mcp` or an assistant tool |
| `backend/apps/notifications/AGENTS.md` | Email categories and events, the outbox, the worker, scheduled jobs, delivery | touch email, the worker or a scheduled job |
| `backend/apps/telegram/AGENTS.md` | The Telegram bot's side: linking (codes, Telegram login), the gateway, webhook mode (Telegram posting straight to the site), what the bot does and its confirmations, the Telegram copy of notifications, what a leaked secret allows | touch `apps/telegram`, linking, the bot or Telegram notifications |
| `telegram-bot/AGENTS.md` | The Telegram Serverless relay (JavaScript, runs on Telegram's infrastructure; one of two ways to host the bot): the contract with the gateway, its rules, tests, deployment and the runtime facts nobody has verified | touch `telegram-bot/` |
| `backend/apps/core/AGENTS.md` | Serving the SPA from Django, where the database is, and the tests that read the whole repository | touch `apps/core`, the SPA serving, the database settings or a migration |
| `backend/apps/inventory/AGENTS.md` | Equipment photos: processing, storage, rules, serving | touch photos or media storage |
| `frontend/AGENTS.md` | Design system, colour tokens, dark mode, structure, conventions, pickers, photo and assistant-access screens, tests, gotchas | change anything under `frontend/` |
| `deploy/gcp/AGENTS.md` | Deployment: Cloud Run image, Terraform, release script, Deploy workflow, CI, Dependabot, gotchas | touch `deploy/`, `.github/`, a Dockerfile or a Compose file |
| `docs/decisions.md` | Decisions made while building, with their reasons | are about to reverse a design choice |
| `docs/verification.md` | Dated records of what was verified by hand, and what was not | want to say something was tested against a real client or Google Cloud |

## 1. What this system does

It replaces an internal spreadsheet (kept outside the repository; titled "Store Room
Logistics Tracker" on its first sheet; that was the spreadsheet's name, not the product's, see
"Naming" in section 2). The spreadsheet has four working tabs, which map to app modules:

| Spreadsheet tab | App module | Notes |
|---|---|---|
| Inventory (left, "our equipment") | `inventory` | Owned qty, damaged qty, location. `On loan` and `In room` are **derived**, never typed. |
| Inventory (right, "stored by other committees") | `storage` | Derived from the storage ledger. |
| Loan Log | `loans` | One loan has many lines. The sheet's three fixed "return slots" become unlimited return records. |
| Storage Log | `storage` | Ledger of `Put in` / `Took out` entries per committee. |
| Lists | `catalog` | Committees, locations, conditions: editable in the UI. |

Beyond the spreadsheet, the system adds: Microsoft sign-in, invite-only users, configurable roles
with committee scoping, a self-service request and approval workflow, email notifications with
per-user preferences, equipment photos (up to eight per item), an audit log, and **AI assistant
access**: a person connects their assistant by signing it in (a Claude connector: paste the
address, sign in, choose what it may do) or by making a personal access key (Claude Code, an editor, a
script), and the assistant can look things up and carry out the loan and storage workflow *as that
person* through the `mcp` module's endpoint (`POST /api/mcp`). The people's guide is `docs/mcp.md`
(and the tutorial with screenshots in the app, `/settings/assistant-tutorial`); the design is in `backend/apps/mcp/AGENTS.md` and `backend/apps/accounts/AGENTS.md`.

## 2. Product decisions (already agreed with the owner, do not re-litigate)

- **Workflow**: self-service requests with OSC approval. Committee members request loans and
  storage changes; OSC (Operations Support Committee) staff approve, issue, record returns.
- **Naming**: OSC stands for the **Operations Support Committee**, never "Operations Committee".
  Write the full name in sentences ("Ask the Operations Support Committee") and "OSC" in short
  labels ("OSC email", "Stock alerts (OSC)"). Code identifiers keep their names (`is_operations`,
  `operations_email`, `notifications.ops`, `ops_*`); only the words people read change.
- **Product name**: the product is called **Logistics Tracker**, never "Store Room Logistics". It is
  the name in the sign-in heading, the sidebar, the browser tab, the consent screen, the connector
  name (`CONNECTOR_NAME` in `lib/tutorial.ts`) and the OAuth `resource_name` ("NTUSU Logistics
  Tracker"). "Store Room Logistics Tracker" survives only as the old spreadsheet's title. "SU Store
  Room" is a real location in the seed data and stays.
- **Sign-in**: Microsoft Entra ID (OAuth 2.0 authorization code flow). **Invite-only**: an admin
  pre-registers a user's email and role; anyone else who authenticates is rejected.
- **Roles**: configurable. Roles are sets of permission codes chosen from a fixed registry in code.
  Users are also tied to one or more committees; "view all" permissions lift the committee scope.
- **Email**: loan lifecycle, due-soon/overdue reminders, storage confirmations and removal
  reminders, OSC alerts and weekly digest. Every user can opt in or out per event type in their
  settings. Sending goes through SMTP (Amazon SES on Google Cloud, sender `logistics@ntusu.org`), console or
  Mailpit in development; the Microsoft Graph transport was removed on 15 Dec 2026 by the owner's decision.
  Microsoft Entra ID still handles sign-in.
- **Design**: the NTUSU brand system (https://claude.ai/artifact/Q2sfb6jdRiz8etantp7dVF).
  Formal pairing 2: Garet (headings) + Poppins (body). Primary blue `#171B60`, primary red `#86090F`.
  British English, dates like `3 Nov 2020`, times like `08:30am`. See `frontend/AGENTS.md`.
- **Equipment photos**: an item has up to **8** photos (`MAX_IMAGES_PER_ITEM`), each with an
  optional caption of at most 120 characters. The first is the cover shown in lists; changing the
  cover means reordering. `inventory.manage` uploads, captions, reorders and deletes;
  `inventory.view` sees them; retired items keep theirs. Only JPEG, PNG and WebP are accepted (no
  SVG, GIF or HEIC), up to 10 MB each. Photos are private: they are only served by an
  authenticated API endpoint, never by a public URL. See `backend/apps/inventory/AGENTS.md`, "Equipment photos".
- **AI assistants (MCP): read and act.** The owner chose "MCP server, full workflow". A person's AI
  assistant may look things up **and** carry out the loan and storage workflow, including, for staff
  whose role allows it, approving, rejecting, handing over and recording returns. It acts **as that
  person**, with exactly their *current* role permissions and committees, in one of two ways, both
  chosen by the person on their own pages (any signed-in person, no permission to hold; *Read only* is
  always the choice that is selected first, *Read and act* a deliberate one). **Signing in (OAuth)**: a
  Claude connector is given the site's address, sends the person to a consent screen, and the person
  chooses *Read only* or *Read and act* there; the connection lasts 90 days and ten may be connected at
  once. **A personal access key** made on the Profile page, for assistants that cannot sign in (30, 90 or
  365 days and never longer; ten working keys at most). Both work **only** at `POST /api/mcp`, never on
  the REST API, and a session never works there. **OAuth was added at the owner's request on 14 Dec
  2026, reversing the first decision that there would be none** (an assistant was to be configured with
  a header only); it adds no new kind of power, because what it hands out is an access token of the same
  kind as a key (`backend/apps/accounts/AGENTS.md`, "OAuth sign-in"). Out of scope: editing inventory, the catalogue, users,
  roles or settings; photo upload and image bytes; anything about keys or connections (an assistant can
  never widen its own access: only a signed-in person approves, lists or ends them); sessions and
  streaming. Every **change** done through a key or a connection is audited as `via` "MCP: <key or
  assistant name> (<prefix>)"; what it only reads is not recorded. Administrators can switch the
  endpoint, OAuth included, off (`MCP_ENABLED`) and cut a person's keys and connections off by
  deactivating them. See `backend/apps/accounts/AGENTS.md`, "OAuth sign-in", and `backend/apps/mcp/AGENTS.md`, "The MCP endpoint".
- **Telegram bot.** Decided with the owner on 16 Dec 2026, with a second way to host it added on 17 Dec 2026 (the reasons are in `docs/decisions.md`, "The Telegram bot" and "The Telegram bot's second host"). People **link** their Telegram account (a code the bot sends after a `t.me` link started on the site, a code the bot gives for `/link` typed on the site, or "Log in with Telegram"); the typed `@handle` on the profile is **verified** only while it equals the linked account's username, is filled in when left blank, and when it differs the person chooses which to keep. The bot can be hosted **two ways, one at a time** (a bot has one webhook): on **Telegram Serverless** (`telegram-bot/`, a thin relay: no rules, no data; the first way and the default) or by **a webhook straight to the site** (`POST /api/telegram/webhook`, opt-in, off by default: Telegram's own secret-token header proves the update, and the site sends the replies itself). The choice is made with Terraform's `telegram_webhook_enabled` and `python manage.py telegram_webhook set` (`npx tgcloud webhook sync` goes back); **the trade-off the owner accepted** is that in webhook mode the web service holds the bot token too, which with Serverless only the worker does. Either way everything the bot does is decided here, as the linked person, **through the MCP tools** (their current role and committees), **read only until they switch on Read and act** on their Profile page, with a **confirmation tap for every change** (audited as `via` "Telegram"). It looks things up, requests and cancels loans and storage, does the staff steps (approve, reject, hand over, record returns, complete) and has Approve/Reject buttons on new-request alerts. **Every email notification is also sent on Telegram** to people who linked it, pushed by the worker (which always holds the bot token; the web service holds it only in webhook mode), as a **summary without contact details or long free text**, with its own per-category choice. Someone who has not linked gets only the linking handshake and a few rate-limited words; groups are ignored. Out of scope, as for assistants: editing inventory, the catalogue, users, roles or settings. Administrators can switch it off (`TELEGRAM_ENABLED`), unlink a person, and rotate the gateway or webhook secret. The people's guide is `docs/telegram.md`; the design is in `backend/apps/telegram/AGENTS.md`.
- **Language**: British English in UI copy, code comments and docs.

## 3. Tech stack

| Layer | Choice |
|---|---|
| Backend | Python, Django, Django REST Framework, drf-spectacular (OpenAPI), PostgreSQL |
| Auth | Server-side Microsoft OAuth (`msal`), Django session cookie, same-origin SPA (no tokens in the browser). Personal access keys (SHA-256 stored) exist for one purpose only: they authenticate the MCP endpoint. So does the OAuth 2.1 server (authorisation code with PKCE, refresh tokens, dynamic client registration), which hands out tokens of the same kind |
| AI assistants | Model Context Protocol over Streamable HTTP (JSON responses only, stateless), JSON-RPC 2.0 written by hand in plain Django (no MCP SDK), tool arguments checked with `jsonschema`, per-person rate limit counted in PostgreSQL (shared by every instance) |
| Background work | PostgreSQL-backed email outbox plus a single `worker` process (no Redis, no Celery); the same worker delivers the Telegram outbox |
| Telegram bot | Two ways to host it, one at a time. **Telegram Serverless** (https://core.telegram.org/bots/serverless, the default): a JavaScript relay in `telegram-bot/` (no npm packages at runtime, tested with `node --test`, deployed with the `@tgcloud/cli`) that forwards private-chat updates to `POST /api/telegram/gateway` and runs the reply actions it gets back. **Or a webhook straight to the site** (opt-in): Telegram posts to `POST /api/telegram/webhook` with its secret-token header and the site sends the replies. All rules in `apps/telegram` (plain Django, hand-written, no Telegram SDK) either way, the Bot API called with `requests` (the worker's notifications, the webhook's replies and the operator's `telegram_webhook` command), "Log in with Telegram" as OpenID Connect through `PyJWT` |
| Images and media | Pillow (decode, re-encode, strip metadata); Django `STORAGES` with the filesystem (default) or Google Cloud Storage (`django-storages[google]`), chosen by `MEDIA_BACKEND` |
| Frontend | React, TypeScript, Vite, React Router, TanStack Query, Tailwind CSS (NTUSU tokens), Radix UI primitives |
| Package managers | `uv` (backend, `uv.lock`), **Yarn classic 1.x** (frontend, `yarn.lock`) |
| Packaging | Docker for development (the Compose stack, `compose.yaml`, development only) and one application image for production on Cloud Run (`deploy/gcp/Dockerfile`: Django serves the API and the built SPA) |
| Infrastructure (Google Cloud) | Terraform (`deploy/gcp/terraform/`, providers `google`, `random` and `time`, versions pinned in `.terraform.lock.hcl`): Cloud Run service and jobs, Cloud SQL for PostgreSQL, Cloud Storage, Secret Manager, Artifact Registry, Cloud Scheduler, Workload Identity Federation. An operator applies it by hand (`terraform apply`); the pipeline never runs Terraform. The operations guide is `deploy/gcp/README.md` |
| CI and deployment | GitHub Actions: `ci.yml` (the reusable quality gate) and `deploy.yml` (every push to `main`: CI, build and push the image, then `deploy/gcp/release.sh`). Google Cloud trusts the workflow through Workload Identity Federation (no key, no secret), narrowed to this repository, the `main` branch and the `production` environment; Dependabot keeps the dependencies current, and the versions of the tools CI runs (Terraform, actionlint, ShellCheck) are written once, in `.github/ci-tools/Dockerfile`, where it can read them |

## 4. Repository layout

```
AGENTS.md              this file
README.md              short human intro and quick start
compose.yaml           the DEV stack, and the only Compose file (hot reload, Mailpit, bind mounts, `media` volume
                       for photos). Production is not Compose: it is Cloud Run, from `deploy/gcp/Dockerfile`
.env.example           every environment variable, documented
backend/               Django project (commands in section 6, architecture in `backend/AGENTS.md`)
frontend/              React SPA
telegram-bot/          the Telegram bot's code for the Serverless way of hosting it, which runs on Telegram Serverless
                       (JavaScript, a thin relay to the gateway in `backend/apps/telegram`; the other way, a webhook to
                       the site, needs none of it); its own tests (`node --test`), operator guide and
                       `tgcloud.jsonc`. Deployed to Telegram, not to Cloud Run, by `.github/workflows/deploy-bot.yml`
deploy/                everything about running it in production, all under `deploy/gcp/`
deploy/gcp/            Google Cloud (Cloud Run): `Dockerfile` (the one application image), `gunicorn.conf.py`,
                       `precompress.mjs` (build step), `smoke.sh` (checks a running instance), `release.sh`
                       (migrate, stage, smoke-test, promote: what the Deploy workflow runs), and `README.md`, the
                       operations guide (first set-up in order, releases, rollback, one-off commands, break-glass,
                       restores, teardown, and what has not been verified)
deploy/gcp/tests/      `release.test.sh`, which tests `release.sh` against a fake `gcloud` (`bin/gcloud`) and a
                       fake smoke test (`fake-smoke.sh`)
deploy/gcp/terraform/  Terraform for the Google Cloud deployment (one file per concern, plus the committed
                       `.terraform.lock.hcl`, `tests/` for `terraform test`, and a README for the module: inputs,
                       outputs, who may do what)
.dockerignore          the build context of `deploy/gcp/Dockerfile` (the repository root); backend/ and
                       frontend/ keep their own for the Compose builds
.github/workflows/     `ci.yml` (the reusable quality gate), `deploy.yml` (CI, then deploy to Google Cloud
                       on every push to main) and `deploy-bot.yml` (CI, then deploy the Telegram bot's code to
                       Telegram Serverless on every push to main that touches `telegram-bot/`)
.github/ci-tools/      `Dockerfile` (one `FROM image:tag AS name` line per CI tool: the one place their versions
                       are written, read by Dependabot) and `image.sh` (prints a tool's image or tag for the
                       workflows and the guides); section 6, "Tool versions"
.github/dependabot.yml weekly, grouped dependency updates: Actions, Docker, Terraform, npm (frontend, telegram-bot), uv (backend)
docs/mcp.md            the people's guide to AI assistant access (keys, clients, prompts, safety, limits)
docs/telegram.md       the people's guide to the Telegram bot (linking, what it can do, safety, reminders)
docs/decisions.md      decisions made while building, with their reasons (open it before reversing one)
docs/verification.md   dated records of what was verified by hand, and what was not
docs/reference/        git-ignored; the original spreadsheet is kept outside the repository
```

## 5. Git workflow and Conventional Commits (MANDATORY)

Commit **as you build**, one logical change per commit. Never squash a feature series into one
final commit, and never leave a working tree with many unrelated changes uncommitted.

Format: [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)

```
<type>(<optional scope>)<!>: <imperative summary, lower case, no full stop, max ~72 chars>

<optional body: what and why, wrapped at ~100 columns>

<optional footers: BREAKING CHANGE: ..., Refs: #123>
```

Types used here:

| Type | Use for |
|---|---|
| `feat` | A user-visible feature or API capability |
| `fix` | A bug fix |
| `refactor` | Code change that neither fixes a bug nor adds a feature |
| `perf` | Performance improvement |
| `test` | Adding or correcting tests only |
| `docs` | Documentation only (including this file) |
| `style` | Formatting only, no behaviour change |
| `build` | Dockerfiles, Compose, dependencies, build tooling |
| `ci` | CI configuration |
| `chore` | Maintenance that fits nowhere else (gitignore, tooling config) |

Scopes (use the most specific that applies): `accounts`, `auth`, `catalog`, `inventory`, `loans`,
`storage`, `notifications`, `audit`, `api`, `frontend`, `backend`, `docker`, `deps`, `docs`, `deploy`
(Terraform, the deploy scripts and settings, the Cloud Run image's runtime files; the image's
Dockerfile itself is `build(docker)`, and workflow files are `ci`).

Rules:

- One logical change per commit; tests and the code they cover go in the same commit.
- A commit must leave the project in a working state (migrations included, lint and tests green).
- Breaking changes: `!` after the type/scope **and** a `BREAKING CHANGE:` footer.
- Do not commit secrets, `.env` files or generated build output.
- Do not rewrite published history. Do not use `--no-verify`.
- Agent-authored commits end with the attribution footer required by the agent's harness.

Examples:

```
feat(loans): record partial returns with per-batch condition
fix(storage): reject take-out larger than the stored quantity
build(docker): add multi-stage backend image running as non-root
docs: document the notification event catalogue
```

## 6. Commands

Everything runs in Docker, so no Python is needed on the host. Frontend commands can run on the host
(Node 24 and Yarn classic 1.22) or inside the `frontend` container.

### The dev stack

Docker Compose (`compose.yaml`) is for development only. Production is Google Cloud Run, built from
`deploy/gcp/Dockerfile` (see "The Cloud Run image" below and `deploy/gcp/README.md`).

```sh
docker compose up --build           # db, migrate + seed, api, worker, frontend, mailpit
docker compose down -v              # stop everything and wipe the database AND the photos
docker compose logs -f api worker frontend
```

Equipment photos live on the named volume `media`, mounted at `/data/media` in the `api` service
only (it sets `MEDIA_ROOT`; the worker never touches photos). It survives `down` and rebuilds.
The dev `api` runs as root, so the volume needs no setup; the production image does not (below).

| URL | What |
|---|---|
| http://localhost:5173 | The SPA (Vite; proxies `/api`, `/static`, `/django-admin` and the two OAuth discovery documents to the API; answers the other OAuth probe paths with a bare `404`, like Django, see the "Serving the SPA from Django" table in `backend/apps/core/AGENTS.md`). Changing `vite.config.ts` needs the `frontend` container restarted |
| http://localhost:8000 | The API directly; schema at `/api/schema/` |
| http://localhost:8000/api/mcp | The MCP endpoint for AI assistants (`POST` only, needs an access key; also reachable through Vite at `http://localhost:5173/api/mcp`, which is what the Profile page offers). Not in the schema. See `backend/apps/mcp/AGENTS.md` |
| http://localhost:8025 | Mailpit, which catches all outgoing email |

Sign in with the **dev login** shortcut (only while `DEBUG` and `DEV_LOGIN_ENABLED` are on). The seed
step invites `INITIAL_ADMIN_EMAIL` (default `admin@example.com`) as the first administrator.

After changing `frontend/package.json` or `yarn.lock`, renew the container's dependency volume:
`docker compose up --build --renew-anon-volumes frontend`.

### Backend (run in the stack; `docker compose run --rm --no-deps migrate sh -c "..."` works too)

```sh
docker compose exec api pytest -q                   # whole suite (uses the dev database server)
docker compose exec api pytest -q -n auto           # the same, one worker per CPU, as CI runs it
docker compose exec api pytest apps/loans -q        # one app
docker compose exec api pytest apps/mcp apps/accounts -q   # the MCP endpoint, its tools, and access keys
docker compose exec api ruff check .
docker compose exec api ruff format --check .       # drop --check to fix
docker compose exec api python manage.py makemigrations --check --dry-run
docker compose exec api python manage.py spectacular --file schema.yml --validate --fail-on-warn
docker compose exec api python manage.py run_worker --once   # one pass of jobs and delivery (exit 1 if one failed)
docker compose exec api python manage.py prune_item_images --dry-run  # stray photo files (safety net)
docker compose exec api python manage.py telegram_webhook info   # webhook mode: where Telegram delivers (set, delete change it; needs TELEGRAM_BOT_TOKEN; never a Cloud Run job)
docker compose run --rm --no-deps api uv add <package>       # then rebuild: docker compose build
```

To try the MCP endpoint by hand (make a key for the dev admin, call it with `curl`, or run a real client)
see "Trying it by hand" in `backend/apps/mcp/AGENTS.md`; `docs/mcp.md` has the commands for each client. Changing
`MCP_ENABLED` or `MCP_RATE_LIMIT_PER_MINUTE` needs the `api` container **recreated**
(`docker compose up -d`), because `docker compose restart` keeps the old environment.

### Frontend (from `frontend/`)

```sh
yarn typecheck     yarn lint     yarn format:check     yarn test     yarn build
yarn format                    # fix formatting
yarn gen:api                   # regenerate src/api/schema.d.ts from the running API
yarn gen:api:file              # ...or from backend/schema.yml (see the spectacular command above)
```

Run the two `gen:api*` scripts **on the host**: inside the `frontend` container only `frontend/` is
mounted, so `../backend/schema.yml` does not exist there (and `localhost:8000` is not the API).

**After any API change** (endpoint, serializer, filter, enum): run `spectacular`, then
`yarn gen:api:file`, and commit `frontend/src/api/schema.d.ts` with the change. CI fails otherwise.

### The Cloud Run image (from the repository root)

This section is how to check changes locally. Running and operating the deployment (first set-up, releases,
rollback, one-off commands, break-glass, restores, teardown) is `deploy/gcp/README.md`; keep it equal to the
code when a variable, an output, a resource name, a flag or a path it names changes.

```sh
docker build -f deploy/gcp/Dockerfile -t logistics-tracker-run .   # the context is the repo root, not backend/
sh deploy/gcp/smoke.sh http://127.0.0.1:8080                       # 9 checks against a running container
shellcheck deploy/gcp/smoke.sh                                      # in Docker: koalaman/shellcheck
sh deploy/gcp/tests/release.test.sh                                 # the deploy script's control flow, fake gcloud
```

`release.test.sh` needs `sh` and `jq`, and no Google Cloud: on a Windows host run it in a container
(`MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD:/repo:ro" -w /repo alpine:3 sh -c 'apk add --no-cache jq >/dev/null
&& sh deploy/gcp/tests/release.test.sh'`). Run shellcheck over **every** script, as CI does:
`docker run --rm -v "$PWD:/mnt" -w /mnt "$(sh .github/ci-tools/image.sh shellcheck)" .github/ci-tools/*.sh deploy/gcp/*.sh deploy/gcp/tests/*.sh deploy/gcp/tests/bin/gcloud`; and lint the workflows with `docker run --rm -v
"$PWD:/repo" -w /repo "$(sh .github/ci-tools/image.sh actionlint)"` (it finds `.github/workflows` from the repository
root). The images are the pinned ones: see "Tool versions" below for where, and why, they are not typed here.

One image runs the web service, the `migrate` job and the `worker` job (the jobs override the command). It
needs a database and the usual environment (`SECRET_KEY`, `PUBLIC_BASE_URL`, `ALLOWED_HOSTS`, `DB_*`); there
is no Compose file for it. To try it as Cloud Run runs it, start a throwaway Postgres and the image on a
throwaway network (name everything `lt-deploy-*` so only your own containers are ever removed) with
`--read-only --tmpfs /tmp --memory 1g --user 10001`, publish `127.0.0.1:18080:8080`, and set
`ALLOWED_HOSTS=127.0.0.1`. The `PORT` variable (8080 in the image) is the port gunicorn listens on. `docker
run ... --entrypoint sh <image> -c "python manage.py migrate && python manage.py seed_defaults"` is the migrate
job, and `--entrypoint python <image> manage.py run_worker --once` the worker job (add `--no-healthcheck`: the
image's `HEALTHCHECK` is for a running service). A one-off command on Cloud Run is the same thing with the
worker job's `python` command and replaced arguments (`gcloud run jobs execute NAME-worker
--args=manage.py,COMMAND`), so a command can be tried exactly that way in Docker first. The Postgres container's
`/var/run/postgresql` shared through a volume with `DB_HOST` set to that directory is the Cloud SQL unix
socket, and `--network none` on the app proves nothing else is used.

### Terraform (`deploy/gcp/terraform/`)

There is no Terraform on the host; run the pinned image against the directory. `init -backend=false` needs no
state bucket and no credentials. The image is read from `.github/ci-tools/Dockerfile` (see "Tool versions" below),
so run this from the repository root:

```sh
tf() { MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/deploy/gcp/terraform:/w" -w /w "$(sh .github/ci-tools/image.sh terraform)" "$@"; }
tf fmt -check -recursive      # drop -check to fix
tf init -backend=false        # downloads the providers into .terraform/ (git-ignored)
tf validate
tf test                       # plans the module against mock providers (tests/*.tftest.hcl): no credentials
tf providers lock -platform=linux_amd64 -platform=linux_arm64 -platform=darwin_amd64 \
    -platform=darwin_arm64 -platform=windows_amd64    # after a provider change: commit the lock file
```

`tf` is a function, not a variable holding the command line: a command line kept in a variable and expanded
unquoted is split at every space, so it fails in a checkout whose path has one (this repository's own path does:
`docker: invalid reference format`). The `"$PWD/..."` inside the function is quoted, so it does not.
`MSYS_NO_PATHCONV=1` stops Git Bash on Windows turning `-w /w` into a Windows path (`the working directory
'W:/' is invalid`); it is ignored elsewhere. Quote `"$PWD"` in every documented command for the same reason:
`apps/core/tests/test_documented_commands.py` fails on an unquoted one and on a command line kept in a variable.

`validate` checks names, types and references against the provider's own schema, and `test` proves the module
plans and that its own rules (derived settings, the connection budget, the refusals) behave, which is as far as
either can go without a Google Cloud project: **nothing here has been planned or applied against a real
project**. `deploy/gcp/terraform/README.md` documents the module (inputs, outputs, the IAM table, bootstrap). Never
commit `terraform.tfvars`, state, a plan or `.terraform/` (all git-ignored); `terraform.tfvars.example` and
`.terraform.lock.hcl` are committed.

### Tool versions (CI and the commands above)

Dependabot updates what it can parse: literal `FROM image:tag` lines in a Dockerfile, the `image:` of a Compose
service, GitHub Actions `uses:`, Terraform providers, npm and uv. It does **not** read an image named in a
workflow (`docker run`, a `services:` or `container:` key; its documentation lists `docker://` actions as
unsupported and says nothing of the others) and it cannot read a version typed in a Markdown file. So each tool
version has **one home that it does read**, and everything else derives from that home or is checked against it:

| Tool | Home (what Dependabot reads) | Who uses it |
|---|---|---|
| Terraform CLI, actionlint, ShellCheck | `.github/ci-tools/Dockerfile`: one `FROM <image>:<tag> AS <name>` line each (its own `docker` entry in `dependabot.yml`, its own pull request, commit prefix `ci(deps)`) | `sh .github/ci-tools/image.sh NAME` prints the image (`--tag` prints just the tag). `ci.yml` runs actionlint and ShellCheck with it and hands the tag to `hashicorp/setup-terraform`; the commands in this file and the guides use it too |
| PostgreSQL that CI tests against | the `db` service of `compose.yaml` (the `docker-compose` entry) | the `backend`, `contract` and `image` jobs run `docker compose up --detach --wait db` instead of a `services:` container, so CI tests the version development runs |
| uv in the images | a `FROM ghcr.io/astral-sh/uv:<version> AS uv` stage in `backend/Dockerfile` and in `deploy/gcp/Dockerfile` | `COPY --from=uv` (the same grouped docker pull request bumps both; the test requires them to agree) |
| Terraform's lower bound | `required_version` in `deploy/gcp/terraform/versions.tf` (a range, not a pin) | the pinned Terraform must satisfy it; the guides say "Terraform 1.9 or newer", which must be what it says |

`backend/apps/core/tests/test_tool_pins.py` enforces this: the tracked file pins exactly the tools that are used,
each with a literal tag; no workflow or document types `hashicorp/terraform:...`, `rhysd/actionlint:...` or
`koalaman/shellcheck:...`; no workflow names an image by hand (a heuristic over `docker run` lines and
`image:`/`container:` keys); the Compose file names a PostgreSQL and the CI jobs that need a database
start it; the pinned Terraform satisfies `required_version` and the guides' "or newer" matches it; the two
Dockerfiles that install Python packages name one uv and every `COPY --from=` names a stage; and
`dependabot.yml` has an entry for every directory that holds a Dockerfile and for the Compose files. **To add a
tool:** add a `FROM` line to `.github/ci-tools/Dockerfile`, use it through `image.sh`, and add its name to
`EXPECTED_TOOLS` in that test. Floating major tags in one-off commands in these guides (`alpine:3`,
`python:3.13-slim`) are not pins: nothing in CI or in a release runs them.

## Gotchas that apply everywhere

- **Vite and `sed -i`.** An in-place rewrite by `sed -i` can be missed by the dev server's watcher
  and leave a stale module (symptom: a "not defined" error that the file no longer contains). Edit
  files with the editor tools, or `touch` the file.
- **Windows and Git Bash.** Arguments like `/tmp/x` are rewritten to Windows paths for `docker`
  commands; use relative paths or pipe through stdin (`docker compose exec -T api python - < file`).
  `${VAR:-default}` does not work in `package.json` scripts on Windows.
- **Bind mounts and file watching.** Docker Desktop does not forward file events, so the dev
  container turns Vite polling on (`VITE_USE_POLLING`).
- **The `postgres:18` image stores its data under `/var/lib/postgresql`, not `.../data`.** Its `PGDATA` is
  `/var/lib/postgresql/18/docker` and its declared volume is `/var/lib/postgresql`, so the Compose file mounts
  `pgdata` there. A volume that holds PostgreSQL 17 files is **refused with an explicit error** and the `db`
  container exits (checked against a throwaway volume: nothing is lost, and nothing starts), so a 17 stack is
  moved by dump, `docker volume rm` of the old `pgdata` and restore, or in development `docker compose down -v`.
  Do not `docker compose up` the new Compose file against the running development stack's volume.
- **`localhost` can hang on Windows after a container restart.** Docker Desktop's IPv6 port forward
  (`[::1]`) can stall a published port once its container has been recreated (symptom: `curl
  http://localhost:8080` times out while `http://127.0.0.1:8080` answers at once). Use `127.0.0.1`
  when testing from the host; it is not a bug in the stack.
- **Dev server binds to localhost** on the host. Only the container binds `0.0.0.0`. Do not expose
  the dev server (dev login) to a network.
- **Dev users look "invited".** Dev login bypasses Microsoft, so `microsoft_oid` stays empty and the
  Users page shows "Invited". That is expected in development.
- **A killed `runserver` reload can leave the `api` container up and dead.** A syntax error written while
  editing (a script that rewrote files badly did it) made Django's autoreloader stop with "Unable to configure
  filter", and the container stayed `running` while refusing connections. `docker compose restart api`
  fixes it; look at `docker compose logs api` first when Vite shows `ECONNREFUSED`.
- **Do not reflow code with a script.** A line re-wrapper corrupted four Python files while this was built.
  Edit with the editor tools, and run `ruff format` for layout.
- **`MSYS_NO_PATHCONV=1` breaks a native Windows `curl` that is given a `/tmp/...` file.** This file advises
  setting it for `docker` commands, and with it set Git Bash no longer turns `/tmp/x` into the Windows path, so
  a native `curl -o /tmp/x` writes to `C:\tmp\x`, which does not exist: `curl: (23) client returned ERROR on
  write`, after a correct `200` (it looked like a flaky service, 60 seconds of `000`, until the pattern was
  found). `smoke.sh` therefore changes into its own temporary directory and names its files relatively, which
  works with or without the variable. Do the same in any script that hands curl a file.
