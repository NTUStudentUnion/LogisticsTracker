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

## The Telegram bot (16 Dec 2026)

**What was run.** Against the dev stack's PostgreSQL, through Django's test client and the real URL configuration: the whole `apps/telegram` suite (linking by a code in both directions, the typed-handle rules, the Profile API, Telegram login against stubbed endpoints, the gateway's authentication, bounds, de-duplication and rate limit, every command, confirmations, the read-only wall, staff steps, returns, both guided requests, unlinking, the Telegram copy of notifications and its delivery, the settings), plus the existing MCP, notifications and accounts suites. The security-relevant checks were repeated by mutation (27 deliberate breaks to the site's code and a threaded one; every one fails the suite except one **equivalent** mutant, dropping the explicit already-linked check, which the database's unique constraint answers identically). The relay (`telegram-bot/`) was tested with `node --test` against a fake `sdk`.

**What was not, and cannot be from here.**

- **Nothing has talked to real Telegram.** No bot was created, no Telegram Serverless project exists, no webhook was set, no Telegram login was completed and no message reached a phone. The Bot API client, the "Log in with Telegram" flow (its endpoints, claims and the `telegram:bot_access` scope) and the shapes of updates are written from Telegram's documentation and tested with stubs of it.
- **The Serverless runtime's limits are undocumented** where they matter: execution time, the `fetch` timeout, whether a handler that throws is retried, whether `crypto.subtle` exists, and what an empty `schema.js` should contain. The relay uses only `fetch`, `kv`, `cache` and `api`.
- **`@tgcloud/cli` was installed, never logged in.** `tgcloud push`, `run` and `webhook` have not been run, and the deploy workflow has not run on GitHub.
- **Nothing has been planned or applied against Google Cloud**, as for the rest of the Terraform (`terraform validate` and `terraform test` ran against mocks).
- **The new screens were driven in Chrome (Playwright, at 1100 and 390 px) against a throwaway mock API, not the real backend** (the shared dev stack has Telegram off): the Telegram card in its states, the Telegram login round trip and an error return, the confirm-before-link step, the handle choice, the notification table and the Users markers. No screen reader, Firefox or Safari, and the dark theme only for the card.
- The notifications' Telegram HTML was checked for escaping, not rendered in Telegram.
- **How the bot's code gets to Telegram is read from the CLI's source, not run.** `tgcloud push` refuses a bot that already has code when the project "has never synced", and `.tgcloud/` is git-ignored, so `deploy-bot.yml` runs `tgcloud fetch`, then `push` (never `--force`), then `webhook`. The consequence is that the repository wins: anything edited in @BotFather in the meantime is overwritten (and `push` lists it).

**Also run, and what it showed.** The relay: 477 `node --test` tests on Node 24 (and in a `node:20` container), `npm audit` clean, 80 deliberate breaks to `relay.js` and `config.js` over two rounds (the ones that survived led to new tests or are equivalent). Frontend: `yarn typecheck`, `lint`, `format:check`, `test` (561) and `build`. Terraform (`hashicorp/terraform` 1.17.3, a copy of the module without the operator's `terraform.tfvars`): `fmt`, `init -backend=false -lockfile=readonly`, `validate` and `test` (95 runs, mocks only). actionlint over the workflows. The whole backend suite with the repository mounted and the dev image's missing `psycopg_pool` installed (`pytest apps`, 3,291 tests including the repository-wide document, contract and tool-pin tests; without that package two `apps/mcp` tests fail in the stale dev image, with or without this feature). Running it with the repository mounted caught one regression the dev container cannot (it skips those tests): a new read of `settings.TELEGRAM_BOT_TOKEN` outside `botapi.py`, which the deploy contract forbids so that only the worker's code path can need the token. The confirmation claim and the update de-duplication were also run with real threads, and a read-then-write claim was shown to create four loans.

**Adversarial review (16 Dec 2026).** An independent reviewer read the code, the relay, the workflows and the guides and ran probes against them. Verified findings, all fixed and tested: the first paragraph of a new-request alert and the remarks inside a damaged-return alert reached Telegram (the tests then used synthetic rows; `test_notify_privacy.py` now drives every real event with sentinel contact details and free text); a superscript or Arabic-Indic digit made the gateway answer 500 and put the person's text in the log; the daily counter job deleted the live ten- and fifteen-minute limiter rows (resetting the guess limit); with no bot token a message spent its attempts and failed for good within the hour; HTML cut mid-tag made Telegram refuse the message; the relay passed any parameters and any button through (a `web_app` or foreign link, `deleteMessage`); the relay's `configure` task accepted Terraform's public placeholder. Accepted and documented, not changed: `Verified` means "equal to the username Telegram last reported", which can go stale if a username is recycled; a person with two tabs can confirm a different account from the one the first tab previewed (it needs their own session). Not built, pending the owner's reading of "OTP sent by the site": a code the site shows and the person sends to the bot. Unverified hypotheses from the review: whether `tgcloud webhook` prints anything sensitive into the Actions log; whether Serverless `fetch` forwards `Authorization` across a redirect; HTML links in message text (`<a href>`) are not refused by the relay.

**The gateway's request body (17 Dec 2026).** Whether Telegram Serverless' `fetch` sends a `Content-Length` for the relay's string body is not documented, and the gateway used to answer `411` to anything without one (the bot would have been silent). It now also reads a chunked body, after the secret, from the server's input stream (`backend/apps/telegram/AGENTS.md`, "The gateway"). **Run by hand against the production server** (gunicorn 27.0.1, `gthread`, started inside the dev `api` container, requests from Python's `http.client` and a raw socket): a chunked body in 50-byte and 1-byte chunks was read and answered `200`; an empty or non-JSON chunked body `400`; exactly 64 KiB `200`, one byte more `413`, five megabytes `413` (the client's write ended in a broken pipe, as the connection is closed once the gateway has answered); a wrong secret `401` and no header at all `411`, neither of them waiting for a body; a request with both `Content-Length` and `Transfer-Encoding` never reached Django (gunicorn refuses that pair itself with `400 Invalid HTTP Header`). **Not run:** a request from Telegram's runtime, so which of the two headers it sends is still unknown.

## The Telegram bot's webhook mode (17 Dec 2026)

The second way to host the bot: Telegram posts to `POST /api/telegram/webhook` and the site sends the replies (`docs/decisions.md`, "The Telegram bot's second host"; `backend/apps/telegram/AGENTS.md`, "Webhook mode"). **Nothing was run against real Telegram, and no webhook was set.**

**What was run.** Against the dev stack's PostgreSQL, through Django's test client and the real URL configuration, with the Bot API stubbed (`responses`): the whole `apps/telegram` suite (814 passed and 1 skipped when only `backend/` is mounted; the skipped test reads `telegram-bot/` and passes with the repository mounted), which includes the new `test_webhook.py`, `test_replies.py` and `test_webhook_command.py` and the webhook cases of `test_settings.py`; and all of `apps/core/tests` with the repository mounted (553 passed; `test_db_pool.py` left out, because the dev image lacks `psycopg_pool`), including `test_deploy_contract.py` (both cases of `telegram_webhook_enabled`, the three callers of the Bot API client, the webhook secret read in `webhook.py` alone, no `telegram_webhook` as a job) and the documents-equal-code tests. The Terraform changes were checked with `terraform validate` and `terraform test` against mock providers (the author's run; a clean `init -backend=false` could not be completed in that checkout, because the operator's `.terraform` records the real state bucket and `init` asked for Google credentials). By hand, against gunicorn (`gthread`, one worker, started in the dev `api` container; the production image was not used) with a made-up bot token: the right secret, a lower-case header name and the trailing-slash path were accepted; chunked bodies were read and handled; a repeated update was handled once; a wrong or missing secret was `401`, no secret configured `503` for every request, and no token `503` only with the right secret; with the kill switch on a person got one polite line and nothing else; the previous secret was accepted during a rotation; a body over 64 KB was `413` and one with neither a length nor chunking `411`; Telegram's real Bot API refused the made-up token with `401` and a proxy that went nowhere gave no answer, each logged as a code only and each answered `200`; and the log never held the token, the secret or the words typed. That refusal is the only contact there has been with Telegram. The reviewer then ran the finished tree: the whole backend suite in the dev stack (3528 passed, 120 skipped because `.github/`, `deploy/`, `docs/`, `frontend/` or `telegram-bot/` are not mounted there, and the two `apps/mcp` tests that fail in the stale dev image, which lacks `psycopg_pool`), `apps/core/tests` and `test_webhook_command.py` with the repository mounted (609 passed, none skipped), `ruff check` and `ruff format --check`, `makemigrations --check`, and with the pinned Terraform image `fmt -check`, `validate` and `test` (98 passed, mock providers, the operator's own `terraform.tfvars` masked).

**What was not, and cannot be from here.**

- **Telegram's side of the contract.** `setWebhook`, `getWebhookInfo` and `deleteWebhook` against a real bot; that Telegram sends the `secret_token` back in `X-Telegram-Bot-Api-Secret-Token` and that Cloud Run passes the header through untouched; what Telegram does with a non-2xx (its retries and whether it keeps the order of updates), how long it keeps updates it could not deliver, and how `allowed_updates` and `max_connections` behave. All of it is written from Telegram's documentation and from stubs of it. `max_connections` 4 is a guess, not a measurement.
- **Time.** Whether Telegram's delivery timeout allows a cold start of the web service, or a request that makes up to five Bot API calls of up to ten seconds each (about fifty seconds in the worst case); Cloud Run's request limits and concurrency for this endpoint. The gunicorn run above is not the production image on Cloud Run.
- **Google Cloud.** Nothing was planned or applied: the new secrets, their placeholder versions, the access grants and the web service's environment have never met Secret Manager or Cloud Run (`terraform test` uses mock providers). None of the `gcloud` and `docker` commands of `deploy/gcp/README.md`, section 17 (adding and reading secret versions through standard input, running the command in a container of the application image with `-e NAME`, the loop that puts a placeholder over a secret) was run against a project.
- **Changing modes.** `telegram_webhook set` replacing the webhook Telegram Serverless manages, and `npx tgcloud webhook sync` putting it back, were not run (no Serverless project exists, and `tgcloud push`, `run` and `webhook` have never been run).
- **The bot token.** What revoking it does to the webhook Telegram holds is unobserved.
- **The dev stack.** Webhook mode was not run in the Compose stack as a whole (the tests and the gunicorn run above used their own environment). `compose.yaml` passes `TELEGRAM_WEBHOOK_SECRET` and `TELEGRAM_WEBHOOK_SECRET_PREVIOUS` to the containers, so it can be, with a test bot's token and a tunnel.
- **Mutation was done by hand and no script is kept.** The 27 breaks of 16 Dec 2026 predate the webhook. For this work the implementing agents applied deliberate breaks to each new part, ran the tests that should notice, and restored the file; every one made a test fail: in `webhook.py` (the secret check dropped, replies sent inside the transaction, the bot-token check dropped, the kill switch ignored, a notice not rate limited or charged to the update's own bucket, the body read before the secret, a failure, a malformed update or a rate limit answered 500, 400 or 429, the chat taken from the reply and not from the update), in the shared gateway steps (`==` for the constant-time comparison, no body bound, no de-duplication, the update recorded outside the transaction, an exception's text in the log), in `replies.py` (the chat or the press not checked, any method, any parameter, any link, no action limit, a Telegram refusal not caught), in the command (the secret token left out, http allowed without the flag, the previous secret sent, the secret printed, no redaction), in the settings (no character check, no maximum, the placeholder rule removed), in the contract tests and in the Terraform switch (the web service always, or never, given the three secrets). The reviewer re-ran one of them: with the secret check in `webhook.py` removed, 16 tests of `test_webhook.py` failed. The breaks are not repeatable from the repository, and the new tests have not been through a mutation tool.
- Two `apps/mcp` tests fail in the stale dev `api` image (and `test_db_pool.py` cannot be collected) because it lacks `psycopg_pool`, with or without this work.

## The Telegram bot meets the real service (17 Dec 2026)

The first time anything here ran against Telegram and Google Cloud together, by hand, on the production project, in the order of `deploy/gcp/README.md`, section 17 (webhook mode) and the optional login step of section 16. What it showed, and what it still has not.

**Seen to work.**

- **Terraform against the real project.** Three applies (the secrets and placeholders and grants; the switches and the bot's username; the login client id) each planned and applied without a destroy and without moving traffic, and the Deploy workflow then made the revision that serves, created after the secret versions. This is more than `terraform test` could show: the module itself was first applied on 15 Dec, and these are the first real plans of the Telegram resources.
- **The bot and its webhook.** `getMe` accepted the token. `setWebhook` (through `telegram_webhook set`, run on the operator's machine with the values read from Secret Manager into the environment) was accepted, and `getWebhookInfo` (`telegram_webhook info`) reported the site's address, no pending updates and no last error.
- **Telegram's header reaches the application.** Real messages written to the bot were answered `200` by `POST /api/telegram/webhook` and logged as handled (`kind=message actions=1`). So Telegram does send the secret token in `X-Telegram-Bot-Api-Secret-Token`, and Cloud Run passes it through. Probes without it were `405` (GET) and `401` (no secret, a wrong one); the gateway answered `503` because no gateway secret exists in this mode.
- **"Log in with Telegram", as far as the callback.** Telegram showed its confirmation screen for the site (so the client id and the Allowed URL were accepted), returned the person to `/api/auth/telegram/callback`, the code was exchanged with the client secret, and the ID token **verified in full** (signature against Telegram's keys, issuer, audience, expiry, state and nonce).
- **What the ID token really holds** (names and kinds only; read from the log line that `oidc._describe_claims` writes): `aud` (text), `exp` and `iat` (numbers), `family_name`, `given_name`, `iss`, `name`, `nonce`, `picture`, `preferred_username` (text), **`id` as a string of ten digits** and **`sub` as a string of nineteen**. Telegram's documentation shows `id` as a number and its discovery document does not list it. The first version of the check accepted a number only and refused the real token (`no_account_id`, three times); it now takes a number or the canonical decimal text of one (`oidc._account_id`). Telegram **does echo the nonce**, so the lenient check in `verify_id_token` can be made strict. `sub` is **not** the user id (nineteen digits), which is why it is not a fallback.

**Not seen yet.**

- **A completed login link.** Until someone has done one with the fix deployed, the claim that `id` is the same number the bot sees as `from.id` is a belief: it is what the documentation says (the `profile` scope returns the "user ID"), and it is what the bot's recognition of that person after linking will prove or disprove.
- **Whether the switch "Allow Messages" does what the code assumes.** That a person who leaves it off and never presses Start is refused (`403`, or `400 chat not found`), that the outbox then marks `can_message` false and the Profile card says so, and that writing to the bot undoes it, are all written from the Bot API's documented rules and tested with stubs. No refusal from Telegram has been seen.
- **Replies reaching a phone.** The site handed the Bot API one reply for each message it handled; nobody looked at what arrived, and a refusal would be a WARNING that was not searched for.
- **Telegram's retry, ordering and delivery-timeout behaviour,** and what revoking the bot token does to the webhook. Unchanged from the entry above.

## The interface revamp (22 Dec 2026)

In headless Chromium (Playwright) against the development stack run without Docker, with made-up data, signed in as an administrator.

**Seen to work.** `typecheck`, `lint`, `format:check`, the Vitest suite and `build`. Screens looked at by eye at 390px and 1366px, light and dark. axe-core 4 (WCAG 2.0 to 2.2 A and AA, and its best practices) reported nothing on 22 routes and the sign-in page at both widths and both themes, nor on the return dialog, the notifications panel and the More sheet. No page was wider than its window at 320px, or with the browser's default font size set to 32px at 390px and 1280px. With reduced motion no animation ran; with reduced transparency the tab bar was solid; focus returned to the button that opened a dialog or the More sheet. The production build served by Django with `SPA_DIST_DIR`, under its Content-Security-Policy, logged no error on the pages tried.

**Not seen.** No real phone or tablet, no Safari or Firefox, and no screen reader. No person other than an administrator was signed in for the screenshots (what each role is shown is covered only by the unit tests of the menu and the dashboard's words). No backend code changed; its suite passed (3,750 tests), some of which read the documents edited here.

