# Core app (`backend/apps/core`)

Serving the built SPA from Django, where the database is, and the tests that read the whole repository. The conventions every backend app follows are in `backend/AGENTS.md`.

## Housekeeping (`apps/core/housekeeping.py`, `apps/core/jobs.py`)

`delete_in_batches(queryset)` is what every scheduled clean-up deletes with: batches of 1,000 rows, at most 20
batches per run, the filter applied again to each batch (so a row that stopped matching stays), the remainder
left for the next run. `jobs.py` registers `housekeeping-sessions` (daily): it deletes expired rows of
`django_session`. Sessions are kept in the database and every visit to the Microsoft sign-in address writes
one, signed in or not, so nothing else would ever remove them. The email and OAuth clean-ups are in the apps
that own those rows (`apps/notifications/housekeeping.py`, `apps/accounts/jobs.py`); how long mail is kept is
in `backend/apps/notifications/AGENTS.md`.

## Serving the SPA from Django (`apps/core/spa.py`)

Cloud Run runs one container with no proxy in front, so Django serves the built SPA itself. It is **off by
default** (`SPA_DIST_DIR` empty): the dev stack (Vite) and the tests are unchanged. **`SpaMiddleware` is the
specification** of how the app is served (routing, the bare `404`s, the response headers): until 15 Dec 2026
a Caddyfile was another, and was removed with the production Compose stack (`docs/decisions.md`). With `SPA_DIST_DIR` set to the `yarn build`
output (the Cloud Run image sets it to `/app/spa`), `settings.py` inserts `SpaMiddleware` straight after
`CommonMiddleware` (so the `Host` is checked first, and a POST to a page is a `405` before the CSRF check
can answer `403`). It reads the directory into memory at start-up; a missing directory or `index.html` stops
start-up.

| Path (matched case-insensitively) | Answer |
|---|---|
| `/api` (including `/api/health` and `/api/live`), `/static`, `/django-admin`, `/healthz`, and anything beneath | Django, untouched. An unknown API path is still Django's own 404 (**HTML, not JSON**: that is how it already was, and it is not index.html), and `/api/v1/loans` still redirects to the slash form |
| `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server` (and anything beneath them) | Django (they are in `BACKEND_PREFIXES`): the OAuth discovery documents of `backend/apps/accounts/AGENTS.md`, "OAuth sign-in". The classifier checks them **before** the next row, so they are never answered with a `404` |
| `/.well-known/oauth-*`, `/.well-known/openid-configuration*`, `/authorize`, `/token`, `/register` (all but the two documents above) | A bare `404` for every method. These are the paths an OAuth client probes by default; this server's own endpoints live elsewhere (`/oauth/authorize` is an SPA route, the rest are under `/api/oauth/`), so a client that guesses gets a clean answer instead of the shell with a `200` (`docs/mcp.md` relies on it). **Django and the Vite dev server answer the same set**: a path beneath `/token`, `/register` or `/authorize` is a 404 as well (`/token/x`; `/tokens` and `/authorized` are not), capitals do not matter, and a percent-encoded spelling is decoded first. The Vite dev server (the `noOAuthProbes` plugin in `frontend/vite.config.ts`, matching in `frontend/src/lib/oauthProbes.ts`) behaves the same, and forwards the two documents to the API with the exact lower-case spelling (`oauthDocumentPath`), so the development address the Profile page offers (`http://localhost:5173/api/mcp`) behaves like production for an assistant that signs in or probes. Two tests hold them together: `test_spa.py` (`TestWhoAnswersWhichPaths`: the constants are written out, and a table of sample paths gives the expected answer of `classify` for each) and `oauthProbes.test.ts` (the same table against the Vite plugin's `isOAuthProbe`, and the plugin's lists against `spa.py`'s constants, read as text). Keep the two tables equal |
| a malformed path: `..` or `.` segment, `//`, a backslash, a control character or NUL | `404` |
| any method but `GET` and `HEAD` | `405`, `Allow: GET, HEAD` |
| a missing file under `/assets/` or `/brand/` | `404`, never the shell |
| `/favicon.ico` | the bytes of `FAVICON_SOURCE` (`/brand/ntusu-symbol-colour.png`, the icon `frontend/index.html` names; `TestTheFavicon` holds them equal) as `image/png`, unless the build has a `favicon.ico` of its own; `404` without either, never the shell. Crawlers and favicon services ask here before reading the page, and the shell made Claude show another site's icon. The Vite dev server has no such alias |
| a file in the directory | the file |
| anything else, and `/index.html` | `index.html` with `200`, so client-side routes and reloads work |

- **The headers**, on every file it serves (`TestTheHeadersOnEveryKindOfFile` writes them out). `/assets/*`: `Cache-Control: public, max-age=31536000,
  immutable`. `/brand/*`: validators only. The shell and any other file: `no-cache`. All of them: the
  Content-Security-Policy, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and
  `X-Frame-Options: DENY`, plus `ETag` / `Last-Modified` with `304` support. Django's own middleware adds
  HSTS (when `SECURE_COOKIES` is on) and `Cross-Origin-Opener-Policy`.
- **The CSP is computed at start-up** from the built `index.html`: `script-src 'self'` plus the sha256 of every
  inline script (today only the pre-paint theme script), so the hash is never typed twice. A test works out the
  expected policy for the committed `frontend/index.html` on its own (the directives written out, the hash
  taken with `hashlib` over the one inline script it finds) and requires `content_security_policy` to equal it;
  `prepaint.test.ts` requires the page to hold exactly one inline script. Editing the script needs no
  other change: the hash follows it.
- **Compression happens at build time.** `deploy/gcp/precompress.mjs` writes `.br` and `.gz` beside each
  compressible file; the middleware finds them (they are never URLs of their own) and negotiates
  `Accept-Encoding` with q-values, `Vary: Accept-Encoding`, and a different `ETag` per encoding. API responses
  are **not** compressed (see `docs/decisions.md`).
- **Safe by construction.** A path from the client is only ever a dictionary key, never a file name, so nothing
  outside the directory can be reached; hidden files and symbolic links are skipped at load. The directory is
  refused if it holds more than 64 MiB (it is held in memory).
- **A backend route must live under one of the four prefixes** (`BACKEND_PREFIXES`) or the SPA would shadow it
  when it is on. `test_spa.py` walks the URL configuration and fails if one does not.
- Tests: `apps/core/tests/test_spa.py` serves a temporary directory (headers, fallback, exclusions, methods,
  traversal, compression, start-up errors). Its CSP check reads the committed
  `frontend/index.html` and is skipped in the dev `api` container (only `backend/` is mounted there); CI runs it,
  and so can you: `MSYS_NO_PATHCONV=1 docker run --rm --network logistics-tracker_default -v "$PWD:/repo:ro"
  -w /repo/backend -e DEBUG=true -e DATABASE_URL=postgres://tracker:tracker@db:5432/tracker
  logistics-tracker-api pytest apps/core/tests/test_spa.py -q -p no:cacheprovider`.

## Request body limit (`apps/core/middleware.py`)

`RequestBodyLimitMiddleware` sits straight after `HealthCheckMiddleware`, before the session, `Host` and CSRF
checks (the first things that could read a body). A request that **declares** a `Content-Length` over 1 MiB
(`limits.MAX_REQUEST_BODY`) gets `413` `{"detail", "code": "request_too_large"}` without the body being read. A
request that declares none (chunked) is let through, and nothing is lost: Django's WSGI request reads at most
`CONTENT_LENGTH` bytes, so with no length the view sees an empty body. Left alone, because each bounds its own
body: the photo upload (`/api/v1/items/<id>/images/`, 10 MB), `/api/mcp` (1 MiB, JSON-RPC errors) and
`/api/oauth/*` (16 KB, RFC 6749 errors). `apps/core/limits.py` also holds the free-text and list limits that the
loan and storage serializers share with the assistant tools; `test_limits.py` fails if `mcp/tools/support.py`
differs. Tests: `test_body_limit.py`, `test_limits.py`.

`USE_X_FORWARDED_HOST` is off (`test_forwarded_host.py`): every proxy passes `Host` through unchanged.

## Where the database is (`config/database.py`)

Two ways to say it, and **exactly one** may be used (both, or half of the second, stops start-up):

| Form | Variables | Used by |
|---|---|---|
| URL | `DATABASE_URL` (`postgres://user:password@host:5432/name`; blank counts as unset; the default is the dev stack's) | the dev stack, CI, the image build's `collectstatic` |
| Parts | `DB_HOST`, `DB_NAME`, `DB_USER` (all required together), `DB_PASSWORD` (taken exactly as given, no URL encoding), `DB_PORT` (optional) | Cloud Run with Cloud SQL |

For Cloud SQL `DB_HOST` is the **directory** of the unix socket Cloud Run mounts when the instance is attached,
`/cloudsql/PROJECT:REGION:INSTANCE`; libpq adds the file name `.s.PGSQL.5432` itself, so a value that already
ends in the socket file is refused with a message saying so. The parts form also sets a `connect_timeout` of 10
seconds, so a database that is down fails a request quickly instead of holding it until Cloud Run's timeout.
`DB_CONN_MAX_AGE` (default 60) is how long a connection is reused; `CONN_HEALTH_CHECKS` is always on, so a
connection that went stale while an instance had no CPU (Cloud Run only gives CPU during a request) or after a
database restart is replaced before use. With gunicorn's threads each thread holds a connection, so an instance
holds at most `workers x threads` of them: the arithmetic against Cloud SQL's `max_connections` is in
`deploy/gcp/gunicorn.conf.py`. `apps/core/tests/test_database_config.py` and `test_settings.py` cover the parsing.

### The connection pool (`DB_POOL_MAX_SIZE`, off by default)

Unset or `0` is no pool and exactly the behaviour above. A value from 1 to 64 gives each gunicorn **worker
process** one `psycopg_pool.ConnectionPool` through Django's own support (`OPTIONS["pool"]`, Django 6.1.4,
psycopg 3.3.10, psycopg-pool 3.3.4), shared by that process's threads, and sets `CONN_MAX_AGE` to 0 (Django refuses a
pool next to a persistent connection, so a non-zero `DB_CONN_MAX_AGE` stops start-up rather than being ignored, as
does a pool on anything but PostgreSQL). It is on only for the Cloud Run **web service** (Terraform's
`database_pool_size`); development, the tests, `migrate` and `worker` never set it. `config/database.py` holds the
numbers, each with its reason beside it: `min_size` 0 (nothing is opened at start-up or held in reserve),
`timeout` 10 s, `max_lifetime` 30 min, `max_idle` 60 s, `reconnect_timeout` 10 s, and a `check` of our own.

How a request meets it (all of this was run, with real connections and a real gunicorn, in `test_db_pool.py`):

- **Borrowing and returning.** The first query, or the view's transaction (`ATOMIC_REQUESTS`: the first thing a
  view does), borrows a connection; Django gives it back when it closes the wrapper, which with `CONN_MAX_AGE` 0 is
  `close_old_connections` on `request_finished`, sent when the response is closed (after the last byte for an
  ordinary response). A request that never queries (the SPA's files, `/api/live`) never borrows. The health
  middleware, the MCP view (not atomic: the key lookup and the rate-limit charge borrow it, in autocommit), an error
  that ends in a `500` and a DRF `404` all return it at `request_finished`. **A streamed response** would hold it
  until the transfer ended, so `DatabasePoolMiddleware` (outermost, `apps/core/middleware.py`) closes the wrapper as
  the response leaves the chain, before the body is sent (`apps/core/dbpool.py`); the photo file endpoint is the one
  streamed response. Nothing in the code runs a thread of its own that touches the database: the `on_commit` hooks
  (the `last_used_at` write, the worker trigger) run in the request's thread on its connection.
- **When the pool is exhausted** a request waits `timeout` (10 s), then psycopg_pool raises `PoolTimeout`, which
  Django re-raises as `OperationalError` (the original is `__cause__`). `DatabasePoolMiddleware.process_exception`
  turns that into `503 {"detail", "code": "service_busy"}` with `Retry-After: 5`; the MCP view answers 503 in
  JSON-RPC's shape; `/api/health` says `{"status": "unavailable"}`. The same happens when the database is down
  (the connection attempts are made in background threads and only fail the waiting request by timing out).
- **A connection the server closed** (a restart, `pg_terminate_backend`) is found by the check when it is
  borrowed and replaced in the same request, with no error. psycopg_pool's own check finds dead connections one
  at a time and pauses 0, 1, 2, 4... seconds after each failure: with four dead ones the first request took 6.5 s,
  and with eight it failed with `PoolTimeout` after 10 s although live replacements were on the way (measured).
  `check_connection` (ours) tests the whole pool at once when one fails, and the same request took 0.01 s.
- **Cloud Run's CPU throttling.** The pool's maintenance threads (adding connections, shrinking when idle) run only
  while the instance has CPU, which is during a request, so nothing may depend on them *between* requests:
  closing idle connections (`max_idle`) is best-effort, which is why the Terraform budget counts the pool's maximum;
  a connection that died while the instance slept is found by the check when the next request borrows it, and the
  replacements are made by threads that have CPU because a request is in flight. `reconnect_timeout` is 10 s
  because the library's five minutes keep a failed reconnection attempt pending with pauses that grow to a minute,
  during which no request starts another: after a 40 s outage the first request that succeeded came 22 s after
  the database was back, against immediately with 10 s (measured by switching `ALLOW_CONNECTIONS` off and on).
- **The fork.** `preload_app` is false (a test holds it), so the application is imported in each worker after the
  fork; Django builds the pool lazily, in the first thread that needs a connection, in that worker. A pool is never
  inherited. The pool starts 1 scheduler and 3 worker threads in each process.
- **Logging.** The `psycopg.pool` logger is set to WARNING in `LOGGING`: at INFO it writes two lines for every request.

Tests: `test_db_pool.py` (unit tests of the refusal, then gunicorn in a subprocess against the test database, one
worker of eight threads with a pool of two, `pool_settings.py` and `pool_urls.py` beside it), `TestPool` in
`test_database_config.py`, and the pool cases in `test_settings.py` and `test_gunicorn_conf.py`.

## Testing

- The SPA served by Django (`apps/core/tests/test_spa.py`): builds a small dist directory in `tmp_path` (with a
  secret beside it for the traversal cases) and a fresh `Client` with `SpaMiddleware` in `settings.MIDDLEWARE`,
  as `settings.py` would put it. The test client reads a literal `//x` as a host, so double slashes are sent
  encoded (`/%2Fx`); `deploy/gcp/smoke.sh` and the container checks send the real thing. The CSP test is described above ("Serving the SPA from Django").
- Migration safety (`apps/core/tests/test_migration_safety.py`, no database): `problems(source)` reads a
  migration's `operations` with `ast` and applies the rule in `backend/AGENTS.md`, "Conventions to follow". The test over the repository's
  migrations passes today only because the twelve that exist are grandfathered, so the rest of the file is what
  proves the guard: a parametrised list of what it must let through (a new table, a nullable or `db_default`
  column, an index ...) and what it must refuse (every operation named in `backend/AGENTS.md`, a `NOT NULL` column with
  only `default=` as in `audit` 0002, an unreadable `operations`), and the marker rules. It was checked by
  mutation (treating `RemoveField` as harmless, treating every `AddField` as safe, accepting a marker with no
  reason: each fails the suite) and against a real migration file: a throwaway `RemoveField` migration made the
  test fail with a readable report, and the same file with a marker passed.
- The connection pool (`apps/core/tests/test_db_pool.py`, with `pool_settings.py` and `pool_urls.py`): starts the
  production server, `gunicorn -k gthread` with one worker, eight threads and a pool of two, in a subprocess on the
  test database (about 15 seconds), and sends it real requests. It proves, with the pool on: more threads than
  connections are all served and the server (`pg_stat_activity`, by `application_name`) never holds more than the
  pool; each kind of request (REST, refused, failing with a `500`, the health probe, an assistant call, nobody signed
  in) gives its connection back (three times the pool's size in a row are all answered); four photo downloads that
  stop reading do not hold two connections; terminated connections are replaced without an error and without a
  delay; an exhausted pool answers `503` within the wait in each of the three shapes, `/api/live` still answers, and
  everything recovers. The pool cannot be switched on inside the test process (the test client never sends
  Django's request signals, which are what give a connection back), hence the subprocess. Checked by mutation
  (psycopg_pool's own check instead of ours, no early release for a stream, no `503` mapping: each fails it).
- The deployment's contract (`apps/core/tests/test_deploy_contract.py`, no database; skipped in the dev `api`
  container, which mounts only `backend/`, and run in CI and with the repository mounted as in "Serving the SPA from Django", above): reads the
  Terraform, the workflows, `release.sh`, the Cloud Run Dockerfile and the settings as text and requires that (1)
  every `vars.GCP_*` a workflow reads is one Terraform prints (with the meaning the workflow gives it) and the
  reverse, and `release.sh`'s `GCP_*` names are all put in the environment by `deploy.yml`; (2) every environment
  variable and secret Terraform gives Cloud Run is read by the settings, and every variable the settings read is
  provided by Terraform or the image or listed, with a reason, in `NOT_SET_BY_TERRAFORM`; (3) Cloud Run's probe
  paths are ones `HealthCheckMiddleware` answers for any `Host`, and the liveness probe is the one that does not
  ask the database; (4) each workload is given only the secrets it uses (`secrets.tf`'s `web_`, `migrate_` and
  `worker_secret_names`: the Microsoft sign-in certificate reaches only the web service, because `apps/accounts/microsoft.py`
  is its one reader, and the SMTP password only the worker, because only `run_worker` calls delivery; likewise the Telegram
  bot token the worker's, and the web service's only with `telegram_webhook_enabled` (`apps/telegram/botapi.py` is read
  only through the outbox, which only `run_worker` calls, the webhook's replies, which only `webhook.py` reaches, and the
  operator's `telegram_webhook` command, which no Terraform file runs as a job) and the Telegram gateway, webhook and
  login secrets only the web service (the webhook's only with that switch, and read by `webhook.py` alone), read by the
  `_telegram_secret("NAME", n)` helper pattern in `settings.py`, both cases of the switch held to the lists), and the service and the jobs run as the accounts those lists assume, and (5) the bot-username rule in
  `variables.tf` is `_TELEGRAM_USERNAME` in `settings.py` word for word. Checked by mutation (the liveness default back to `/`, a workflow reading an unprinted
  variable, Terraform setting a name nothing reads, the code reading a new variable nobody provides: each fails).
  It cannot show that Google accepts any of it, only that the hand-written parts have not drifted apart.
- The Terraform module's inputs (`apps/core/tests/test_terraform_inputs_documented.py`, no database; skipped in the dev
  `api` container like the contract test): the `variable` names of `deploy/gcp/terraform/variables.tf` must equal the
  inputs in the tables of that directory's `README.md` (between "Inputs" and "Outputs") and the `name = value` lines,
  active or commented out, of `terraform.tfvars.example`, and the variables without a default must be exactly
  `project_id`, `github_repository` and `smtp_host`, which both guides name. Adding, renaming or removing an input
  means changing all three. Checked by mutation (a README row removed, an example line removed, a stale name added
  to the example, a variable added to `variables.tf` alone: each fails with the names that differ).

## Documents that must equal the code

Each fact has one home, and where a document has to repeat it a test compares the two. They read the
documents as text, by heading and table (never by line number), skip when only `backend/` is mounted (as
`test_deploy_contract.py` does), and say which document, which heading and what to add or remove. Each also
asserts that it found a plausible number of entries, so a renamed heading fails it instead of passing on
nothing. Run them with the whole repository mounted (the command under "Serving the SPA from Django").

| Fact | Home (the code) | Documents compared | Test |
|---|---|---|---|
| The assistant tools: names, read or change, permission, `destructive` | `apps/mcp/registry.py` (`REGISTRY`) | `backend/apps/mcp/AGENTS.md` "The tools"; `docs/mcp.md` "What the assistant can and cannot do" | `test_docs_mcp_tools.py` |
| Permission codes, the read-only ones, the ones no tool needs | `apps/accounts/permissions.py`, the tool registry | `backend/AGENTS.md` "Permission codes" | `test_docs_permissions.py` |
| Email categories (default, permission), the events under each, transactional mail, scheduled jobs and the daily housekeeping | `apps/notifications/catalog.py`, the `send(..., event=...)` calls (read with `ast`), the `@job` registry | `backend/apps/notifications/AGENTS.md` "Notifications" | `test_docs_notifications.py` |
| Numbers the guides quote (photos per item, caption length, key and connection counts and lifetimes, request and reply sizes, page sizes, the request limit) | the constants in `apps/inventory/images.py`, `apps/accounts/`, `apps/core/limits.py`, `apps/mcp/` | root `AGENTS.md`, `docs/mcp.md`, the `mcp`, `core` and `inventory` guides | `test_docs_limits.py` |
| The index of nested guides, and every relative link and backticked `backend/`, `frontend/`, `deploy/`, `docs/`, `.github/` path | the files themselves | every Markdown file (the history documents `docs/decisions.md` and `docs/verification.md` are exempt from the path check) | `test_docs_index.py` |

**To add a comparison**: find the home (a registry, a constant, a decorator), write the document's list as a
table under a stable heading, and use the helpers in `apps/core/tests/docs_support.py` (`section`, `tables`,
`code_spans`, `difference`, `needs_repository`). Prefer asserting that a set read from the document equals a
set read from the code. For a number in prose, add a `(document, constant, phrase)` line to `PHRASES` in
`test_docs_limits.py`, with the phrase built from the constant; when a sentence is reworded, change its
phrase with it. Check a new test by mutation: remove one entry from the document and see it fail with a message
that says what to edit. **Not compared here**: the environment variables (`test_deploy_contract.py` compares Terraform with the
settings; nothing compares the documents' lists of them), the Terraform inputs (they have their own test,
`test_terraform_inputs_documented.py`, above) and the frontend's own lists.

## Gotchas

- **The SPA is only served when `SPA_DIST_DIR` is set, and it is read at start-up.** Rebuilding the frontend
  needs an `api` restart (the Cloud Run image is rebuilt anyway). It shadows nothing the backend owns, but only
  because the backend lives under `/api`, `/static`, `/django-admin` and `/healthz`; a route anywhere else is
  answered with `index.html` (a test fails first). See "Serving the SPA from Django", above.
