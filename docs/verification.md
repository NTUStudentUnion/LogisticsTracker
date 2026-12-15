# What has been verified, and what has not

Dated records, moved out of the engineering notes so those stay short. They say which clients, images and tools were run by hand, against what, and what was not tried.

## AI assistant access (MCP and OAuth)

**What has been verified with real clients, and what has not.** On 13 Dec 2026, against the dev stack:

- Python SDK 2.3.0 (modes `auto`, `legacy` and `2026-07-28`, negotiating 2026-07-28, 2025-11-25 and
  2026-07-28), Python SDK 1.30.0 and TypeScript SDK 1.32.2 (2025-11-25) connected, listed the tools, called
  them, and got `-32602` for an unknown tool (and, before the fix recorded in `docs/decisions.md`, for bad arguments,
  which they now get as an `isError` result).
- With a member's key, staff's key and a read-only key the SDKs also took a loan from request to final
  return and a storage entry from request to completion through the write tools, were refused where they
  should be (a member's `approve_loan`, a read-only key's `request_loan`, a take-out larger than what is
  stored, a missing `reason`), and the emails reached Mailpit through the worker. The dev data that run left
  (an item "MCP live stool", a few loans and entries, two "mcp-live-*" users) is harmless and its keys were
  revoked.
- The Inspector CLI 2.13.0 listed the tools and called `whoami` and `search_inventory`.
- `curl` (Git Bash, and Windows PowerShell's `curl.exe`) was run for the commands in `docs/mcp.md` and for
  most of the refusals in its troubleshooting table; the kill switch, the rate limit and the `-32020` header
  mismatch were checked in the earlier verification step and not repeated.

**OAuth, verified on 14 Dec 2026 against the dev stack through Vite** (`http://localhost:5173`): Python SDK
2.3.0 completed the whole flow by itself (the `401`, both discovery documents, dynamic registration, PKCE,
the token exchange, `tools/list` and `whoami`) with a scripted consent, once choosing *Read only* (12 tools,
no write tool, although the client had asked for both scopes) and once *Read and act* (23 tools,
`can_act` true). The real consent page was driven in a browser (Playwright, the dev login): a signed-out
visitor is sent to sign in and back with the request intact, an unknown client gets "This request cannot go
ahead" with no way out to anywhere, *Read only* is selected first even for an assistant that asked to act,
choosing *Read and act* shows the warning and sends `scope_choice`, and the redirect carried the code, the
`state` and `iss`; a token from that code worked at `/api/mcp`, showed in the Profile list with "Last used",
was disconnected from the Profile page (focus lands on the list's heading), and stopped working at once with
the `401` challenge. Narrow phone width and the dark theme were looked at.

**The real claude.ai connector, verified on 15 Dec 2026 against production** (`https://logistics.ntusu.org/api/mcp`,
by the owner, in claude.ai): added as an organisation connector (Claude read the name "NTUSU Logistics
Tracker" from the protected-resource metadata and detected OAuth with dynamic client registration; the
tutorial's four Claude screenshots come from this), then *Connect*, the Microsoft sign-in and the consent
screen with *Read and act*; back in a chat, Claude called `whoami` and reported the administrator's account,
role and permissions and *Read and act* access. The connector's icon in Claude was then another site's (the
apex domain's, as `/favicon.ico` was the HTML shell); the fix is in `docs/decisions.md` and was not yet seen
in Claude when this was written.

**Not verified:** the OAuth flow from Claude Code, VS Code or Cursor; the refresh path against a real client (the SDK's token lasted
an hour; the path is tested in `test_oauth_http.py`; the claude.ai check above ran for minutes, not past an hour);
Claude's connector settings driven by Claude itself (Claude in Chrome refuses to open Claude's Settings pages,
so the owner did it). Also not verified: a live Claude
Code, VS Code or Cursor session. `claude mcp add` was checked against
`claude mcp add --help` (2.1.346) and Claude Code's documentation, VS Code's file against its documentation,
and Cursor's file not at all (its documentation addresses redirected to another product's site, so the page
could not be read). Also not verified: the Inspector's web page and releases after 2.13.0; the rate limit across several gunicorn workers or Cloud Run instances; and a
production stack beyond the gunicorn checks recorded in `deploy/gcp/AGENTS.md` (the Caddy checks of that time
concerned the Compose production stack, removed on 15 Dec 2026).

## The Cloud Run image and the deployment pipeline

Verified for real on 13 Dec 2026 (Docker Desktop; **not** on Google Cloud, so Cloud SQL, Cloud Storage with
real credentials, Cloud Run's front end, Workload Identity Federation and GitHub Actions are untested):
`docker build` (image 388 MB on disk, 86 MB compressed); `migrate` and `seed_defaults` as a one-shot job on
`--network none`, reaching Postgres only through a shared unix socket directory, and `pg_stat_activity` showed
every app connection as a unix socket one; the web service with PORT 8080, uid 10001, `--read-only`, tmpfs
`/tmp`, 1 GiB and 1 CPU (about 150 MB idle); `smoke.sh` 9 of 9; headers compared with `deploy/Caddyfile` line by
line (the Caddyfile has since been removed with the Compose production stack; Django's own headers are now the
specification and `test_spa.py` writes them out) (the same, plus Django's HSTS and `Cross-Origin-Opener-Policy`, and no `header -Server`: gunicorn names
itself); `//`, `..`, `%2e%2e`, backslash, NUL and dotfile paths all `404` or the shell, none a file; a `SIGTERM`
while a 520 KB asset was being read slowly through a tiny receive window let the response finish (all
bytes) and the container exit with status 0 in under 6 seconds, inside Cloud Run's 10; three simultaneous
40-megapixel PNG uploads with transparency (the documented worst case) peaked at about 840 MB of the 1 GiB limit
and all returned 201 with no out-of-memory kill, so 1 GiB works but with little to spare and 2 GiB is the number
to give it; the photo path (`add_image`, read, delete) against `fsouza/fake-gcs-server` through
`STORAGE_EMULATOR_HOST`; and in a real browser (Playwright, a `DEBUG` build bound to `127.0.0.1` with the dev
login) a deep-link reload, sign-in, adding an item, uploading a photo that then displayed from the bucket, the
brand logos, no console errors apart from the expected 401 and 404, the pre-paint theme script running under the
CSP **by hash** (with the bundle blocked, a dark device still got the `dark` class) and an injected inline
script being refused.

The pipeline as a whole was then checked end to end as far as it can be without a project, from a clean
`docker build --no-cache` of the image (the numbers above held): the three probe paths against a `Host` that is not
in `ALLOWED_HOSTS` (`/api/health`, `/healthz` and `/api/live` `200`, every other path `400`; `/` was the liveness
probe before this check found that), `/api/live` answering `200` while the database was stopped
(`/api/health` `503`), the worker job's exact command (exit 0, and exit 1 when the database cannot be reached),
`release.sh` against the fake `gcloud` (199 of 199 under busybox `ash` and under `dash`), `actionlint`, `shellcheck`
and `terraform fmt`, `validate` and `test` (21 runs), every `gcloud` flag in the scripts, workflows and
documents against `gcloud` 595.0.0's `--help`, every `uses:` tag and `with:` input against the action's own
`action.yml`, every repository path in the documents, and `apps/core/tests/test_deploy_contract.py` (`backend/apps/core/AGENTS.md`).
What none of that can show (a real `terraform apply`, Workload Identity Federation, Cloud Scheduler calling the
Cloud Run Admin API, Cloud SQL's `public` schema rights and the Cloud SQL connector end to end, real Cloud Storage
with Application Default Credentials, the `Host` Cloud Run's probes really send, which address `gcloud` reports
for the live service (the smoke test of step 6 needs it in `ALLOWED_HOSTS`; the guide's smoke test is given
`public_base_url`, not `service_url`), a rotation replacing instances, and the first runs of the workflows and
Dependabot on GitHub) is listed in `deploy/gcp/README.md`, "What has not been verified".

## The first deployment to Google Cloud (15 Dec 2026)

Project `ntusu-517719`, region `asia-southeast1`. `terraform apply` created all 60 resources at the first attempt
(Terraform 1.17.3); the second apply removed the certificate placeholder, a third set the SES user and removed the
SMTP placeholder. On GitHub, CI passed in full (every job), and the Deploy workflow authenticated through Workload
Identity Federation, built and pushed the image, and ran the `migrate` job (so the Cloud SQL connector, the
database password secret and the `public` schema rights all worked) and created the candidate revision, whose
startup probe on `/api/health` passed. The candidate's `/api/health` smoke check passed, and `/` answered `400`:
`gcloud` reports the **hashed** address (`ntusu-logistics-wc7ai7qtqq-as.a.run.app`, and `candidate---` plus it for
the tag) in `status.url` and the tag's `url`, not the project-number one Terraform puts in `ALLOWED_HOSTS`. Traffic
never moved. By hand, the project-number candidate address answered `200` where the hashed one answered `400`,
and the service lists the project-number address in its `run.googleapis.com/urls` annotation, so `release.sh` now
tests that form. Entra refused a certificate ending 31 Dec 9999 ("Key credential end date is invalid") and accepted
one for 100 years.
