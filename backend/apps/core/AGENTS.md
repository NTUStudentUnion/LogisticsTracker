# Core app (`backend/apps/core`)

Serving the built SPA from Django, where the database is, and the tests that read the whole repository. The conventions every backend app follows are in `backend/AGENTS.md`.

## Serving the SPA from Django (`apps/core/spa.py`)

Cloud Run runs one container and has no Caddy, so Django can serve the built SPA itself. It is **off by
default** (`SPA_DIST_DIR` empty): the dev stack (Vite), the tests and `compose.prod.yaml` (Caddy) are
unchanged, and `deploy/Caddyfile` stays the specification. With `SPA_DIST_DIR` set to the `yarn build`
output (the Cloud Run image sets it to `/app/spa`), `settings.py` inserts `SpaMiddleware` straight after
`CommonMiddleware` (so the `Host` is checked first, and a POST to a page is a `405` before the CSRF check
can answer `403`). It reads the directory into memory at start-up; a missing directory or `index.html` stops
start-up.

| Path (matched case-insensitively) | Answer |
|---|---|
| `/api` (including `/api/health` and `/api/live`), `/static`, `/django-admin`, `/healthz`, and anything beneath | Django, untouched. An unknown API path is still Django's own 404 (**HTML, not JSON**: that is how it already was, and it is not index.html), and `/api/v1/loans` still redirects to the slash form |
| `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server` (and anything beneath them) | Django (they are in `BACKEND_PREFIXES`): the OAuth discovery documents of `backend/apps/accounts/AGENTS.md`, "OAuth sign-in". The classifier checks them **before** the next row, so they are never answered with a `404` |
| `/.well-known/oauth-*`, `/.well-known/openid-configuration*`, `/authorize`, `/token`, `/register` (all but the two documents above) | A bare `404` for every method, as Caddy answers. These are the paths an OAuth client probes by default; this server's own endpoints live elsewhere (`/oauth/authorize` is an SPA route, the rest are under `/api/oauth/`), so a client that guesses gets a clean answer instead of the shell with a `200` (`docs/mcp.md` relies on it). **All three places that answer these paths answer the same set**: a path beneath `/token`, `/register` or `/authorize` is a 404 as well (`/token/x`; `/tokens` and `/authorized` are not), capitals do not matter, and a percent-encoded spelling is decoded first. Caddy's `path` matcher takes a bare path exactly, so `deploy/Caddyfile` lists each endpoint twice (`/token` and `/token/*`); it used to list only the bare path, so on the Compose production stack `/token/x` fell through to the shell with a `200` while Django and Vite answered `404`. The Vite dev server (the `noOAuthProbes` plugin in `frontend/vite.config.ts`, matching in `frontend/src/lib/oauthProbes.ts`) behaves the same, and forwards the two documents to the API with the exact lower-case spelling (`oauthDocumentPath`), so the development address the Profile page offers (`http://localhost:5173/api/mcp`) behaves like production for an assistant that signs in or probes. Three tests hold them together: `test_spa.py` (`TestTheOAuthPathsInTheCaddyfile`: the Caddyfile's `@backend` list holds the two documents, its `@noOAuth` block (`path ...` and `not path <the documents>`) equals `NO_OAUTH_STARTS` and `NO_OAUTH_PATHS` less the documents, and Caddy's matching of sample paths equals `classify`) and `oauthProbes.test.ts` (the same two checks against the Caddyfile, plus Django's lists) |
| a malformed path: `..` or `.` segment, `//`, a backslash, a control character or NUL | `404` |
| any method but `GET` and `HEAD` | `405`, `Allow: GET, HEAD` |
| a missing file under `/assets/` or `/brand/` | `404`, never the shell |
| a file in the directory | the file |
| anything else, and `/index.html` | `index.html` with `200`, so client-side routes and reloads work |

- **Same headers as Caddy**, on every file it serves. `/assets/*`: `Cache-Control: public, max-age=31536000,
  immutable`. `/brand/*`: validators only. The shell and any other file: `no-cache`. All of them: the
  Content-Security-Policy, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and
  `X-Frame-Options: DENY`, plus `ETag` / `Last-Modified` with `304` support. Django's own middleware adds
  HSTS (when `SECURE_COOKIES` is on) and `Cross-Origin-Opener-Policy`, which Caddy does not.
- **The CSP is computed at start-up** from the built `index.html`: `script-src 'self'` plus the sha256 of every
  inline script (today only the pre-paint theme script), so the hash is never typed twice. A test computes it
  for the committed `frontend/index.html` and requires it to equal the one in `deploy/Caddyfile`, so the two
  can never drift; change the script and the Caddyfile, `prepaint.test.ts` and that test all say so.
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
  traversal, compression, start-up errors). Its Caddyfile check reads `deploy/Caddyfile` and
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
| URL | `DATABASE_URL` (`postgres://user:password@host:5432/name`; blank counts as unset; the default is the dev stack's) | both Compose stacks, the dev stack, CI, the image build's `collectstatic` |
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

## Testing

- The SPA served by Django (`apps/core/tests/test_spa.py`): builds a small dist directory in `tmp_path` (with a
  secret beside it for the traversal cases) and a fresh `Client` with `SpaMiddleware` in `settings.MIDDLEWARE`,
  as `settings.py` would put it. The test client reads a literal `//x` as a host, so double slashes are sent
  encoded (`/%2Fx`); `deploy/gcp/smoke.sh` and the container checks send the real thing. The CSP-equals-Caddyfile
  test is described above ("Serving the SPA from Django").
- Migration safety (`apps/core/tests/test_migration_safety.py`, no database): `problems(source)` reads a
  migration's `operations` with `ast` and applies the rule in `backend/AGENTS.md`, "Conventions to follow". The test over the repository's
  migrations passes today only because the twelve that exist are grandfathered, so the rest of the file is what
  proves the guard: a parametrised list of what it must let through (a new table, a nullable or `db_default`
  column, an index ...) and what it must refuse (every operation named in `backend/AGENTS.md`, a `NOT NULL` column with
  only `default=` as in `audit` 0002, an unreadable `operations`), and the marker rules. It was checked by
  mutation (treating `RemoveField` as harmless, treating every `AddField` as safe, accepting a marker with no
  reason: each fails the suite) and against a real migration file: a throwaway `RemoveField` migration made the
  test fail with a readable report, and the same file with a marker passed.
- The deployment's contract (`apps/core/tests/test_deploy_contract.py`, no database; skipped in the dev `api`
  container, which mounts only `backend/`, and run in CI and with the repository mounted as in "Serving the SPA from Django", above): reads the
  Terraform, the workflows, `release.sh`, the Cloud Run Dockerfile and the settings as text and requires that (1)
  every `vars.GCP_*` a workflow reads is one Terraform prints (with the meaning the workflow gives it) and the
  reverse, and `release.sh`'s `GCP_*` names are all put in the environment by `deploy.yml`; (2) every environment
  variable and secret Terraform gives Cloud Run is read by the settings, and every variable the settings read is
  provided by Terraform or the image or listed, with a reason, in `NOT_SET_BY_TERRAFORM`; (3) Cloud Run's probe
  paths are ones `HealthCheckMiddleware` answers for any `Host`, and the liveness probe is the one that does not
  ask the database. Checked by mutation (the liveness default back to `/`, a workflow reading an unprinted
  variable, Terraform setting a name nothing reads, the code reading a new variable nobody provides: each fails).
  It cannot show that Google accepts any of it, only that the hand-written parts have not drifted apart.

## Gotchas

- **The SPA is only served when `SPA_DIST_DIR` is set, and it is read at start-up.** Rebuilding the frontend
  needs an `api` restart (the Cloud Run image is rebuilt anyway). It shadows nothing the backend owns, but only
  because the backend lives under `/api`, `/static`, `/django-admin` and `/healthz`; a route anywhere else is
  answered with `index.html` (a test fails first). See "Serving the SPA from Django", above.
