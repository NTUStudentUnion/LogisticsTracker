# Decisions made while building (not asked of the owner)

Why things were built the way they were. Read this before you reverse or question a design choice. The owner's own decisions are in the root `AGENTS.md`, section 2; these are the ones made while building, which the owner did not ask for.

Recorded so they can be revisited; none contradict section 2 of the root `AGENTS.md`.

- Background work is a small PostgreSQL outbox plus one worker, not Celery/Redis: one fewer service
  to run for an internal tool.
- Tables that would only grow are cleaned by daily jobs in the same worker (`housekeeping-sessions`,
  `housekeeping-email`, `housekeeping-oauth`), not by a cron outside the application or Django's
  `clearsessions`: the job registry already gives a once-a-day run that is safe when passes overlap, it needs
  nothing more on Cloud Run, and each job lives with the app that owns the rows. Deletion is in batches of 1,000
  and at most 20,000 rows of one kind per run, because a first run over a long backlog on a 25-connection
  Cloud SQL instance must not be one huge `DELETE`; the rest goes next day. Sent mail is kept 120 days and
  failed mail 180 (pending mail for ever): 120 is longer than the longest reminder window (90 days) because
  the sent reminder's `dedupe_key` is what stops a repeat. Personal access keys, OAuth connections and the
  audit log are never deleted (they are the audit trail); only codes and OAuth access tokens, which nothing
  refers to, are.
- Caddy is the production edge (static SPA, reverse proxy, automatic TLS), not Nginx. It also caps
  request bodies (1 MB, or 12 MB for the photo upload route) so an oversize body is never read.
  (Removed on 15 Dec 2026: see the next bullet.)
- **Docker Compose became development-only (the owner's decision, 15 Dec 2026).** Production is Google Cloud Run,
  built from `deploy/gcp/Dockerfile`, where Django serves the API and the built SPA. Removed with it:
  `compose.prod.yaml`, `deploy/Caddyfile`, `deploy/backup.sh` and `deploy/restore.sh`, `deploy/README.md` (what an
  operator of Cloud Run still needed from it moved into `deploy/gcp/README.md`: the Entra app registration and
  Graph mail steps, the first administrator, the memory table for photo uploads, the AI assistant operator
  guidance and the note about the early `NOT NULL` migrations), the `build` and `prod` stages of
  `backend/Dockerfile` and `frontend/Dockerfile` (the Caddy image included), the production parts of the CI
  `docker` job, and the production-only variables of `.env.example` (`SITE_ADDRESS`, `HTTP_PORT`, `HTTPS_PORT`,
  `IMAGE_TAG`). Consequences: `SpaMiddleware` (`apps/core/spa.py`) is now the one specification of routing, the
  bare `404`s and the response headers, and its tests write the expected values out instead of comparing them
  with the Caddyfile; the Vite dev server must still match Django (two places, not three); the pre-paint
  test no longer prints a hash for a Caddyfile (Django computes it from the built page); and
  `test_tool_pins.py` no longer requires two Compose files to name one PostgreSQL.
- Django caps request bodies itself (`RequestBodyLimitMiddleware`, `apps/core/middleware.py`), because on Cloud
  Run gunicorn faces the internet with nothing in front: a declared `Content-Length` over 1 MiB is a `413` in the
  API's `{detail, code}` shape; the photo upload, `/api/mcp` and `/api/oauth/` keep their own limits and error
  shapes. The free-text fields and lists of the REST serializers carry the assistant tools' limits
  (`apps/core/limits.py`).
- `USE_X_FORWARDED_HOST` is off. It was set in the first commit "just in case" of a proxy; none of Vite
  (`changeOrigin` off, no `xfwd`), Caddy or Cloud Run changes the `Host`, and with it on a client could choose
  which allowed host `get_host()` reports. Django's CSRF check compares `Origin` with the `Host` as sent, which
  is what the dev proxy sends.
- A display name in an email is quoted with `email.utils.formataddr` (`transports._address`), for `To` and
  `From`: a name pasted into `Name <address>` by hand with a comma or semicolon in it was several addresses
  and Django refused the message, so SMTP retried it six times and gave up.
- Storage quantities are derived from the ledger rather than stored, so they can never drift.
- Storage put-ins may carry an expected removal date, which drives the removal reminders.
- The weekly digest is skipped on a week with nothing to report.
- Rows in lists (committees, locations, conditions, items) are switched off, not deleted.
- Garet is wired as an optional font slot (files not supplied); Poppins stands in until then.
- Yarn classic 1.x, as requested; the lockfile is `yarn.lock`.
- Photos live on a named Docker volume (not a host bind mount) in both stacks, mounted in `api` only
  (removed on 15 Dec 2026: only the development stack remains, and production keeps photos in Cloud Storage):
  a named volume takes its ownership from the image, so the non-root production user can write to
  it with no host-side `chown`, and it works the same on Linux and Docker Desktop. `MEDIA_ROOT` is
  fixed by the Compose files rather than read from `.env`, because it must match the mount path.
- (Removed on 15 Dec 2026 with `deploy/backup.sh` and `restore.sh`: production is backed up by Cloud SQL and
  bucket versioning, `deploy/gcp/README.md` section 9.) Backups are **one archive** with the database and the photos, not two files, so a restore cannot
  pair a database with the wrong photos, and the old `--yes` safety carries over unchanged. The
  scripts reach the volume through a throwaway container of the api image rather than the Docker
  volume's host path (which does not exist on Docker Desktop and needs root on Linux). The database
  dump goes to a file, not a pipe, so a failed `pg_dump` aborts the backup instead of being gzipped.
- Photos keep **no original**: they are decoded, rebuilt from pixels and re-encoded as WebP, so
  metadata cannot leak and there is one format to serve. The cost is that an upload cannot be
  re-processed later (for example to a bigger size); ask for the photo again if that is needed.
- Photos are served by the API rather than from a public or signed URL, so permissions are checked on
  every request and the same code works for the filesystem and GCS. Browsers cache them for a day
  (`private`), validated by an exact `ETag`.
- Image keys derive from a random `token`, not from the row id or a file name: nothing can be guessed
  or traversed, and the key never changes for the life of the row.
- The item row, not the photo rows, is the lock for add, delete and reorder: it exists even when the
  item has no photos yet, so the first two concurrent uploads are serialised too.
- Positions are contiguous from 0 and renumbered on delete, with a *deferred* unique constraint, so a
  reorder can rewrite them inside one transaction. The ninth photo and a stale reorder are `409`s.
- The orphan sweeper (`prune_item_images`) is a command, not a worker job, because it deletes from
  storage and should be a deliberate, observable action; it can be scheduled from the host if wanted.
- The photo gallery reorders with explicit *Move earlier* / *Move later* buttons and sends the whole new
  order each time, rather than drag and drop: buttons work by keyboard and on a phone, and the server
  already takes a complete ordered list. Uploads are sent one at a time (in the order chosen, so the
  photos land in that order and the item lock is never contended) with `XMLHttpRequest`, which gives each
  file a status and a bar with a real percent (`fetch` could only give an indeterminate one). The
  lightbox's open photo is local state,
  not part of the URL. Item thumbnails are hidden in the loan picker on a phone, where the name needs
  the room.
- **Committees have a full name and a division** (the owner asked for pickers that show a committee's full name and
  group by the divisions on ntususg.org/excos). Both are new columns on `Committee`, not a rename: `name`
  stays the short name (`OSC`) because it is what history, emails, the audit log, the spreadsheet and the
  assistant tools already show, and it is unique and referred to everywhere; `full_name` is added beside it
  and a picker leads with it. The five divisions are fixed `Division` choices, not a table: the union has
  had the same five for years and a change is a rare, deliberate event (a code edit and a migration, which
  `test_migration_safety.py` will ask a person to look at, because changing `choices` is an `AlterField`).
  Both columns are `NOT NULL` with a `db_default` of the empty string, so the previous release, which does
  not know them, can still create a committee while a deploy is in flight (`backend/AGENTS.md`, migrations). The
  committees that already exist are filled **once, by migration `0003`** and not by the seed: `seed_defaults`
  runs on every deploy, so a seed that filled blanks would silently put back a full name or division an
  administrator had cleared on purpose, where a migration runs once and only ever fills what is still blank.
  The seed creates a missing committee with all of it and never touches one that exists. The names and
  divisions are the union's own, read from the "Ussociates" page of ntususg.org on 13 Dec 2026; where the
  page disagrees with itself (its heading says "Human Resources Committee", its text and the EXCOs page say
  "Human Resource Committee") the text and the page the owner pointed at won. That page also lists
  the Public Relations Committee (PRC) and the Orientation Liaison Committee (OLC), which the spreadsheet did
  not, so the seed now creates them (twenty committees in all, the nineteen on the page and the union
  itself). The union itself (`STUDENTS UNION`, the default owner) belongs to no division. The assistant's
  `list_committees` returns both fields, because a person says "the Operations Support Committee" and only
  the id will do.
- **Pickers instead of drop-downs for committees and equipment** (the owner asked for a better selection menu with search and
  a category chooser, committees by full name, the divisions of ntususg.org/excos as the categories). The panel keeps focus in
  the search box and moves a highlight (`aria-activedescendant`) rather than moving focus into the list, because the whole
  point is to type, press Down and Enter; the category chips come first as a one-tap filter, with the number of matches in
  each, and typing narrows within the chosen one. Browsing is grouped under headings and a search is one ranked list, because
  headings would interrupt a ranking. Committee tags are coloured by division and every place the colour is used also writes
  the division's name (colour is never the only cue); the five tones are the existing status tokens, so nothing new needed a
  contrast check. `@radix-ui/react-popover` is the one new dependency (the app already uses Radix for dialogs and menus, and
  positioning, collision handling and focus return are not worth rewriting). Multi-select is an inline panel and not a popover.
  The pickers do **not** replace short lists, and the tables and emails still show the short name (`OSC`), which is what
  history and the floor use. The person's own committees are put first (the owner asked for them to be prioritised) as a
  section of their own and not as a category chip: a chip would take them out of their divisions' counts, and a section
  needs no tap. Not built: a real category for equipment (a data-model change, see "Pickers for long lists") and
  highlighting the matched letters in a row.
- **You may only hand out what you hold (found in a review, 15 Dec 2026; not asked of the owner).** `users.manage`
  was enough to make yourself an Admin (an OSC Manager's `PATCH /users/{own id}/` with the Admin role answered `200`),
  and `roles.manage` to add every permission to your own role. The rule chosen is the simplest sound one: unless
  your role grants everything, you may give a person a role, or put a permission into a role, only if you hold
  every permission involved; you may never change your own role; and you may not edit, deactivate, reactivate,
  re-address or delete a person (or edit a role) whose current role holds anything you do not. The last one is what
  stops a manager re-addressing a pending Admin invitation to a mailbox of their own and signing in as the Admin.
  Alternatives weighed: a numeric rank on roles (a new field and a migration, and it cannot express two roles that
  each hold something the other lacks); an "only Admin may touch users or roles" rule (the OSC Manager is meant to
  invite and edit committee members, which must keep working). Subset-of-held is derived from data that already
  exists. One refinement was needed because a seeded OSC Manager holds `loans.view_all` but not `loans.view`, so a
  strict subset would have stopped managers inviting Committee Members: a wider permission includes its narrower
  one for this purpose only (`permissions.IMPLIES`: `*.view_all` includes `*.view`, `*.manage` includes
  `*.request`). Behaviour changes worth knowing: an Admin also cannot change their own role (another administrator
  does it), and a manager who tries to deactivate the last Admin now gets a `403` instead of the old `400` (the
  last-administrator check stays behind it). The frontend was left as it was: the forms show the server's message,
  and the role list in the user form still offers roles the server will refuse.
- **A Telegram username on every profile, a welcome step on first sign-in, and adding people in bulk (16 Dec
  2026).** The owner asked for the three features; **everything below about how they behave (optional fields, who is
  prompted, all or nothing, the limit) is a default chosen while building them, not something the owner specified**, and
  is open to change. *Telegram:* `User.telegram`, kept in the form `@name` (5 to 32 characters, a letter
  first, letters, digits and underscores, no double or trailing underscore: Telegram's own rules, written once in
  `apps/accounts/contacts.py` and mirrored in `lib/profile.ts`, with a test that reads one from the other). The server
  accepts only that form, and the browser does the tidying. The Telegram box (`components/TelegramInput.tsx`) shows
  the `@` as soon as it has focus, puts it in front of what is typed, refuses a second `@` whether typed or pasted,
  and cuts a pasted `t.me` link down to the username; saving and the bulk list also run `normaliseTelegram`, because
  a person who writes `example` means `@example`. An API client that sends `example` has made a mistake worth telling
  it about, so the server does not guess. It is **not unique**: it is only a way to reach someone, a handle may be shared (a committee's
  account), and a unique column would refuse a legitimate entry for little in return.
  *The welcome step:* one page (`WelcomePage`, which replaced `ChooseNamePage`) for the name, the phone number and
  the Telegram username, shown while `display_name_confirmed` or `profile_completed` is false. **Phone and Telegram
  are optional**: the owner asked that people be "prompted to complete" their profile, and a required field would
  lock out anyone without Telegram; making either required later is a validation rule on that page and in
  `ProfileSerializer`, nothing more. The flag is a column (`User.profile_completed`) and not derived from "phone and
  Telegram are not empty", because "optional and left empty on purpose" must stay answered. Migration 0007 sets it
  **false only for invitations that have never signed in**, so people already using the system are not stopped at a
  page on the first request after a release; new accounts take the column's default (false), and `db_default=True`
  keeps a running copy of the previous release, which does not know the column, inserting accounts that are not
  asked. The API accepts `profile_completed: true` and refuses `false`, so an account that has been through the
  step never has to do it again. *Bulk add:* `POST /api/v1/users/bulk/` (`users.manage`), **all or nothing** (a request is one
  transaction, `ATOMIC_REQUESTS`), at most 200 rows (`MAX_BULK_USERS`), each row validated by the same serializer and the same
  privilege rules as a single invitation, so it is no way around "a manager may only grant what they hold". A
  failed list changes nothing, which makes "fix the rows and send it again" safe where "some were added" would
  force the person to work out which. The list is read in the browser (pasted or a CSV file, no new dependency; Excel
  files are refused with the way to save one as CSV), and role and committee **names** are turned into ids there,
  so the server's contract stays the ordinary one and a typo is caught before it is sent. Alternatives weighed:
  adding the good rows and reporting the bad (partial success: the person must work out who was added before sending the
  rest); a server-side CSV upload (a second parser and a multipart endpoint, for no gain over reading it in
  the browser); making `/users/` accept a list (it would change the single invitation's contract, and its
  generated types, to serve a second use). Invitation emails are optional in a bulk add (`send_invitations`, on by default), since
  a list is often prepared before the day people are meant to be told.
- **Microsoft sign-in trusts the token's tenant first, and refuses multi-tenant mode in production (found in a
  review, 15 Dec 2026).** Sign-in binds a Microsoft identity (`oid`) to an invitation by email claims, which the
  issuing tenant's administrators write. With `MS_TENANT_ID` set to `common`, `organizations` or `consumers`
  anyone with a tenant of their own could make an account whose `mail` is a pending invitee's address (the first
  administrator is one) and bind to it ("nOAuth"). So the site does not start in production with one of those, the
  tenant (`tid`) is verified inside `resolve_microsoft_sign_in` before any claim is read, and a blank tenant allows
  nobody. The `email` claim was **kept** (as a fallback after `preferred_username` and `upn`), not dropped: inside
  the union's own verified tenant its administrators set it, and dropping it would lock out people invited by a
  mailbox alias that differs from their sign-in name. Trusting only the immutable `oid` after first binding was
  already the case; trusting only `oid` from the first sign-in would need an administrator to type each person's
  `oid`, which nobody has.
- **A list of named extra directories may sign in too (`MS_EXTRA_TENANT_IDS`, the owner's request, 15 Dec
  2026).** A second Entra directory's people need the site, and the app registration was set to "Multiple Entra
  ID tenants" allowing only that directory and the union's. The aliases stay refused: the list holds directory
  IDs only, the home `MS_TENANT_ID` must then be an ID too, sign-in starts at the `organizations` endpoint and
  `tid` must be one of the named directories. For an extra directory's token only the sign-in name
  (`preferred_username`, `upn`) is matched to an invitation, not `email`/`emails`: a sign-in name is in a domain
  that only the issuing directory can have verified, while a mailbox address is free text to that directory's
  administrators and could name one of the union's pending invitees. The cost is that a person from an extra
  directory must be invited by their sign-in name. What remains trusted is each listed directory's
  administrators, for their own directory's sign-in names, which is what listing it means.
- **Sign-in authenticates to Entra with a certificate, not a client secret (the owner's request, 15 Dec 2026).** An
  Entra client secret lasts at most two years and sign-in stops the day it expires; a self-signed certificate lasts
  until the date written in it, so one made for 100 years outlives the deployment (Entra refused one dated 31 Dec
  9999: "Key credential end date is invalid"). `MS_CLIENT_CERTIFICATE` holds
  the unencrypted private key and its certificate as one PEM text (one secret, so the two cannot drift apart, and no
  thumbprint to copy by hand); MSAL (1.35 or newer) then signs its client assertion with PS256 and names the
  certificate by its SHA-256 thumbprint, never SHA-1. A value that cannot be used (the deployment's placeholder, a
  key that does not belong to the certificate, an encrypted key) leaves Microsoft sign-in off with a warning, rather
  than failing at start-up, because the deployment starts with a placeholder. The client secret was removed, not
  kept beside it: a second credential type would be a second thing that can expire.
- **Emails embed their banner and, for now, write the site's address out instead of linking it (15 Dec 2026).**
  Microsoft 365 filed every invitation as high-confidence spam (`SCL 9`) with SPF, DKIM and DMARC all passing, and
  NTU's tenant hid it entirely. Test messages to an Outlook.com mailbox isolated the cause to any reference to the
  day-old `logistics.ntusu.org`: a link went to Junk, and so did the logo loaded from it as an image, while the same
  email with neither reached the inbox. So the banner travels inside the message (`multipart/related`, `cid:`),
  which is also the better design (no "download pictures" prompt), and `EMAIL_LINKS=false` writes addresses out
  with zero-width spaces in the host name until links stop being penalised; rewording was tried first and changed
  nothing on Outlook.com. NTU's own tenant was stricter: with all that done it still dropped the invitation, and
  tests sent to an NTU mailbox found the sign-in framing was its trigger: "Sign in with your Microsoft account"
  alone sent a plain note to Junk, and "You have been invited" and a "Sign in" button stacked on top until
  nothing arrived (removing any one of them was not enough). The invitation now says "Your access to the NTUSU
  Logistics Tracker", with an "Open the Logistics Tracker" action and no mention of Microsoft, and reached the
  inbox; the sign-in page says which account to use. The banner is the owner's design choice (lockup, rule, "LOGISTICS TRACKER" on one line, lettering
  matched to the lockup's), and the sign-in and consent pages show the same banner as an SVG.
- Dark mode keeps the choice on the account and mirrors it in localStorage, with the account winning, so
  it follows people between devices yet the sign-in page and first paint need no server round trip.
- The pre-paint theme script is inline in `index.html` and allowed by hash in the production CSP, rather
  than an external file or `'unsafe-inline'`: no extra request, and no weaker policy.
- Control outlines (inputs, selects, secondary buttons) are now `line-strong`, darker than the old pale
  `line`, because WCAG asks for 3:1 on a control's boundary. Placeholder text was darkened for 4.5:1.
- Native checkboxes and radios stay native, coloured by `accent-color` and `color-scheme`, so the
  browser draws them for the active theme; their contrast is the browser's, not something we measure.
- Audit tagging uses a context variable (`audit.via`) rather than a `via=` argument on every service
  and `record` call: the loan and storage services stay ignorant of how they were reached, and a new
  entry point is tagged by one `with` around the call. `via` is a short free-text label, not a foreign
  key, so it survives the key being revoked. It names the key by its name **and its display prefix**,
  because key names are not unique (two keys may both be called "Claude", and a leaked key may borrow a
  familiar name): the prefix, which the key list shows too, says which key to revoke. The longest label (a
  60-character name) is 76 characters, inside the 80 the field allows (`backend/AGENTS.md`, data model, `AuditEntry`).
- Access tokens are stored as an unsalted SHA-256 digest, not a slow password hash: the secret is 256
  bits of randomness, so there is nothing to brute-force, and the digest must be a plain indexed
  lookup because the token is the only thing the client sends (no id to find the row by). The
  `lt_pat_` prefix makes the key recognisable to secret scanners and lets malformed input be refused
  before any database call.
- A read-scope token is narrowed by permission code (`read_only` on the registry entry), not by
  trusting each tool to remember to check the scope. The default is "not read-only", so forgetting
  to flag a new permission fails closed.
- Keys expire (30, 90 or 365 days, never "never"), at most ten may be active, and revoking is soft, so
  a forgotten key costs little, a runaway client cannot fill the table and the audit trail keeps its
  rows. Revoking someone else's key is out of scope: administrators deactivate the user instead. A key's
  name may not contain `lt_pat_`, because pasting the key into the name box is the likeliest accident and
  the name lands in lists and the audit log. The numbers and rules are in `backend/apps/accounts/AGENTS.md`.
- The key list is a plain array that includes revoked and expired keys, because the Profile page shows
  their status, and a key that is not yours is a `404`, not a `403`, so ids are not confirmed. The shapes
  are in `backend/AGENTS.md` (API conventions).
- The security-critical rule "a key works only at the MCP endpoint" is enforced by what the REST API
  *does not* have (no token authentication class) and proven by a walk over every endpoint, rather than
  by a deny-list of header values that a new endpoint could forget (`backend/apps/accounts/AGENTS.md` and `backend/apps/mcp/AGENTS.md`, Gotchas).
- The MCP specification moved on while this was planned: its latest revision (2026-07-28) has **no
  `initialize` handshake and no `ping`**, yet most clients in the field still open with `initialize`, so
  the endpoint is **dual-era** and stateless (how: `backend/apps/mcp/AGENTS.md`, "What `protocol.py` does"). The brief named
  2025-06-18 and 2025-03-26 as the older revisions; 2025-11-25 is served as well because it sits between
  them and is what many current SDKs speak. Nothing in the tools differs between eras.
- The modern revision's `Mcp-Method` / `Mcp-Name` / `MCP-Protocol-Version` headers are **enforced**
  (`-32020`), not just accepted, because the spec makes them mandatory so that no intermediary and the
  server can disagree about what a request is. Legacy requests are not asked for them. Batches are
  accepted for every version even though the newest revision says one message per POST; it costs
  nothing and the owner asked for them.
- An `initialize` that asks for the modern version is answered with the newest *legacy* version
  rather than an echo: that version has no handshake, so echoing it would promise semantics the client
  then could not use. The client can disconnect or carry on at the older version.
- Tools declare their access (`permissions`, `write`) in the spec and the dispatcher enforces it, rather
  than each handler checking: one rule (`registry.refusal`) serves both `tools/list` and `tools/call`
  so they cannot disagree, and a guard test walks the registry so a forgotten check on a future write
  tool fails the build instead of being a hole. A malformed spec fails at start-up, not on the first
  call. The check runs **before** argument validation, so a tool a key cannot use is answered with
  "You do not have permission" and never described through complaints about its arguments (the order
  is in `backend/apps/mcp/AGENTS.md`, "How a tool call is carried out").
- Arguments are validated with `jsonschema` against the very schema the assistant was shown, so the
  contract and its enforcement cannot drift; every input schema is a closed object. Results are capped at
  64 KB and lists at 50 rows a page because a result goes into a model's context. NUL and unpaired
  surrogates are refused there for every tool instead of each tool guarding against what PostgreSQL and
  UTF-8 cannot take (`backend/apps/mcp/AGENTS.md`, Gotchas).
- A tool call runs in its own savepoint and builds its result inside it, because a failed tool call is
  still an HTTP `200` and `ATOMIC_REQUESTS` only rolls back on an error status.
- Handlers act as the key's real owner (`ctx.user`), so every service, committee scope and audit actor is
  the person's, "exactly their permissions" by construction; `ctx.can(...)` asks what the *key* may do and
  `ctx.actor` decides what to show, so a key never shows more than the web app would show its owner and
  never advertises an action it cannot take (`backend/apps/mcp/AGENTS.md`, "Gotchas (registry and server)"). There is no tool to manage keys, so an
  assistant cannot widen its access.
- The descriptions of tools that return user-typed text end with a sentence saying it is data, never
  instructions, so the warning is at the point of use as well as in the server `instructions`. Write tools
  also say where emailed text goes (`EMAILED`) and whether a repeat creates a duplicate (`RETRY_*`),
  because a model has nothing else to go on; `contact_email` is not restricted (see "What a stolen or
  steered key can do" in `backend/apps/mcp/AGENTS.md`).
- The endpoint's checks run cheapest and least informative first, so each refusal reveals as little as
  possible: a hostile page learns nothing about keys, a probe without a key learns only "send a key", and
  nobody can spend another person's allowance without holding their key (the order is in `backend/apps/mcp/AGENTS.md`, "What
  the HTTP view does"). The kill switch is a `404`, not a `503`, and a start-up setting, not a database
  flag: to anyone but the operator the endpoint simply is not there, and nobody inside the application, a
  compromised administrator included, can flip it. All unusable keys get one identical `401`, so nothing
  says whether a key is unknown, expired, revoked or its owner switched off.
- **OAuth was first left out and then added at the owner's request (14 Dec 2026).** The first version had
  keys only, as a stated limit: a hosted connector UI that only offers "sign in" could not use the endpoint,
  and the probe paths were answered with a `404` so such a client failed cleanly. The owner then asked for
  Claude's connector to be able to connect by itself, so "OAuth sign-in for assistants" in `backend/apps/accounts/AGENTS.md` exists, and the paths in
  `deploy/Caddyfile`, Django and Vite changed with it (the two discovery documents are the backend's, the other
  probes are still a `404`). `403 insufficient_scope` is still not used: a read-only token calling a write tool
  gets an `isError` result that says what to do, which the model can read and a `403` header cannot.
- **An OAuth access token is an `AccessToken` row, not a new kind of credential.** The endpoint, the effective
  permissions, the audit label, the rate limit and the "only at `/api/mcp`" proof already exist for keys, so
  reusing the row means OAuth could not add a new way to do more than a key can. The price is a nullable
  `connection` FK and two filters (`connection__isnull=True` for the key cap and the key list).
- **The person's choice, not the assistant's request, decides the access.** The consent screen offers *Read
  only* (selected first, always) and *Read and act*; an assistant that asked for both scopes still gets
  *Read only* unless the person chooses otherwise, and one that asked for *read* can be given *Read and act*.
  This is what the owner asked for ("a selection between consenting a read-only or an all-action token"), and
  it keeps the safe default in the person's hands rather than in a client's.
- **Open dynamic registration, bounded.** Claude's connector registers itself (RFC 7591), so registration has
  to be open, and an open endpoint that stores rows is a way to fill the database. It is limited globally
  (60 a minute, 5000 rows, small bodies) rather than per caller, because
  behind Cloud Run's front end the caller's address is not one to trust. Only public clients and only PKCE
  `S256` exist: there is no client secret to leak, and a client that cannot do PKCE is refused. What the
  screen shows is the **destination of the answer** next to the name, because a name proves nothing.
- **A full registration table makes room instead of refusing.** The first version pruned only unapproved clients
  older than 30 days and answered `503` at the cap, so one caller at the allowed 60 a minute filled the 5000 rows
  in about 85 minutes and nobody could register an assistant for up to a month (existing connections kept
  working). Now a client nobody ever approved (no connection, past or present, and no unexpired authorisation
  code) is kept for 12 hours (a person approves within minutes; half a day covers a tab left open) and, at the
  cap, the oldest such clients are removed to make room, so junk is evicted before anything real and a client
  somebody has connected is never touched. `503` remains for the case where every client is in use. The work is
  bounded (at most 20 deletions a registration, no unbounded `DELETE`), and no column was needed: "ever
  approved" is a question about the client's connections. (The documents used to list an `OAuthClient.last_used_at`
  that the model never had; they were corrected.) A flood still costs the oldest *unapproved* clients 83 minutes
  after registering at the allowed rate, which is the point where a real assistant that has registered but not yet
  been approved could be removed; it then registers again.
- **Reuse is punished.** A code presented twice, or a refresh token used after it was replaced, revokes the
  connection (RFC 6819, 9700): a copied secret is far more likely than a client that retried on purpose, and
  the person simply signs in again. The refresh token is replaced on every use, and the previous one is the
  only one remembered.
- **...but a refresh token that was *just* replaced is forgiven for 60 seconds.** The first version had no grace
  at all, so a client that lost the answer to its refresh (a dropped connection, a timeout), or two of its workers
  refreshing together, had its connection revoked and the person had to sign in again; this was found in review,
  before any real client had used the refresh path. Options weighed: (a) leave it (a flaky network ends
  connections); (b) accept the previous token and hand back a new pair (what was built first, simple, but it
  leaves a client that *did* receive the first answer holding a token that is now "previous", which after the
  minute is a revocation hours later when it uses it); (c) derive refresh tokens from a server secret and a
  counter so that a retry can be answered with the *same* token (idempotent, but it changes how every secret is
  made and ties every connection to `SECRET_KEY`); (d) a table of refresh tokens, each with when it was used
  (exact, but a new table and a different lookup, in a deploy where the previous release still rotates tokens
  the old way). Built: **(b) plus an alternate**. A retry within `REFRESH_RETRY_GRACE` (60 seconds, a constant:
  long enough for a client timeout and its first back-off, short enough to be a small window) gets a fresh pair,
  and the token of the answer it replays stays good as `alternate_refresh_hash`, so a client that kept either
  answer works at any later time; using one retires the other. The window is counted from the rotation that
  replaced the token (`refresh_rotated_at`), not renewed by retries. The row is locked and judged from the row as
  it is once held, so two simultaneous refreshes cannot both rotate from the same state. Cost, plainly: a copy of
  the previous token made within that minute gets a working pair instead of a revocation, and the connection of
  the real client is not cut off (so the theft is not noticed then); and where two tokens are good, using one
  retires the other without a revocation, so a copy of the retired one is refused but not noticed. Two nullable
  columns on `OAuthConnection` (`refresh_rotated_at`, `alternate_refresh_hash`): the previous release ignores
  them, and a row it rotated has no (or an old) `refresh_rotated_at`, which means no grace (fail-safe); an
  alternate left behind by an old-release rotation could stay good until the next rotation by this release, a
  window that exists only during a deploy or after a rollback.
- **Connections last 90 days, access tokens an hour.** There is no connection that never expires, as there is
  no such key; an hour keeps a stolen access token short-lived without making the assistant sign in again
  (the refresh token does that quietly), and 90 days is the default a key already has. The Profile page says
  so under the list.
- **The consent screen is a SPA page, not a server-rendered one.** It needs the app's session, theme,
  components and copy, and the discovery documents simply name `{base}/oauth/authorize`. The API behind it is
  session-only and CSRF-protected, which is what stops another site approving a connection for a signed-in
  person. The page is outside the shell and sends the browser away with `window.location.assign`, because the
  answer is an address on another site (or an app's own scheme).
- **The Profile card was cut down, and keys were folded away.** The owner found it bulky. It is now an
  intro, the easy way, a collapsed "Use an access key instead" and then the connected list (the owner asked for
  the keys above the list), with a tutorial page
  (steps as data, screenshots found by name) for the detail; the long explanation that used to sit in the
  card is in `docs/mcp.md`. The key dialog and the consent screen share one scope component so the two cannot
  drift apart.
- **`/favicon.ico` is the union's symbol as it is, and the MCP server names it as its icon.** Claude showed
  the connector with another site's icon (the apex domain `ntusu.org`'s), because `/favicon.ico` was answered
  with the HTML shell and a `200`, so whatever looked for an icon there found none and fell back to the parent
  domain. Django now serves the bytes of `/brand/ntusu-symbol-colour.png` (the icon `index.html` names; a test
  holds the two equal) at `/favicon.ico` as `image/png`, and a missing one is a `404`, never the shell. No
  `.ico` was made: the brand licence allows the logos only as they are, and browsers and favicon services read
  a PNG. `serverInfo` also carries `icons` (MCP 2025-11-25 and later) with the same file's absolute address,
  on an https site only, so a client that reads it need not guess from the domain. Which of the two Claude
  uses is not documented; both are cheap and standard. Favicon services cache, so Claude may keep the old
  icon for a while.
- **The tutorial is one step at a time, and its Claude-side screenshots come from the owner.** The owner asked
  for a step-by-step tutorial rather than a long page, so each step has one instruction, a few sentences and one
  thing to look at, and the step is in the address (a reload, a shared link and the browser's Back button all
  keep the place). Claude in Chrome refuses to open Claude's own Settings pages (under every permission setting),
  and a screenshot of another product's dialog drawn or composed by hand would not be a screenshot, so the
  first version had the click path in words and no Claude screenshot. On 15 Dec 2026 the owner took them in
  claude.ai while adding the production connector; they were cropped to the menu or dialog. They showed that
  Claude's flow had changed (Settings, Plugins, Add, Add custom connector; the address first, then a second
  box in which Claude fills in the name from `resource_name` and detects OAuth), so the tutorial became five
  steps with one screenshot each and the copy box holds the address alone: a name to copy would have
  suggested typing over the one Claude fills in. The screenshots of this site's own screens come from the dev
  stack with placeholder data.
- The `Origin` rule is "absent is fine, present must be ours". The spec only requires the `403`; what is
  ours is `PUBLIC_BASE_URL` plus `CSRF_TRUSTED_ORIGINS` (one list an operator already maintains for the web
  app) plus loopback only under `DEBUG`, so production cannot be opened to localhost by accident. A
  browser-based client hosted elsewhere is refused on purpose; the endpoint is for desktop and server-side
  clients.
- The rate limit is a fixed window, a backstop and not a quota (the owner asked for a protection against a
  looping assistant). It was first a count in Django's cache, cheap but per process; on Cloud Run that means
  per instance and forgotten at scale-to-zero, so it meant little. It is now **a row per limit in PostgreSQL**
  (`RateCounter`), the one thing every instance shares and no new service (the owner does not want Redis).
  Django's database cache backend was not used: its `incr` is a read followed by a write (concurrent calls
  lose counts) and it goes through the request's connection and transaction. One `INSERT ... ON CONFLICT DO
  UPDATE ... RETURNING` is atomic and moves the row to a new window in place, so the table never holds more
  rows than there are limits. To keep the charge out of the request's transaction without a second
  connection (each gunicorn thread pins one of the 25 a small Cloud SQL instance allows) the MCP view is
  exempt from `ATOMIC_REQUESTS` and opens its transaction around the tool call only, so the charge commits
  by itself in autocommit: no row lock is held while a slow tool runs (parallel calls from one person do not
  queue) and a request that fails and rolls back keeps its charge (a loop of failing calls is still limited).
  The cost is one short write per call. Refused requests still count, and only authenticated ones are
  charged. It fails open when the count cannot be made (a backstop must not be what takes the feature down).
  It counts **per person** (the key's owner), not per key: a person may hold ten keys, and a per-key count
  gave ten allowances (so a hijacked or looping assistant only had to be handed more keys).
- **No separate, lower rate limit for write tools** (a review suggested one; not built). The limiter runs in
  the view before the body is parsed, so it does not yet know whether a call is a write; a second budget
  would have to be charged in `call_tool` (inside the request's transaction, which the shared count avoids on
  purpose). The count is now shared, so a write budget would be exact, but it would still be a fixed window
  and an extra write per write call. The honest answer is the documented worst case
  (`backend/apps/mcp/AGENTS.md`, "What a stolen or steered key can do") and the kill switches (revoke,
  deactivate, `MCP_ENABLED`). Revisit it if a lower budget for changes is wanted.
- `last_used_at` is written after the request commits, not inside it: the conditional `UPDATE` takes the
  key row's lock, and a long tool call would otherwise hold it until the end, making a revoke wait. The
  write itself skips a row that someone else holds (`SKIP LOCKED`) instead of queueing behind it, because
  the hook runs before the response is sent and "last used" is not worth a wait (`backend/apps/accounts/AGENTS.md`, "Authentication").
- `AuditEntry.via` is `NOT NULL` with no database default (Django's `AddField(default="")` drops it after
  the backfill). That leaves a short window during an upgrade in which the old code cannot write audit
  entries; it is documented (`deploy/gcp/AGENTS.md`, `deploy/README.md` section 5) rather than closed with a
  `db_default` migration, because the window lasts seconds on an internal tool and a permanent database
  default is a schema change that nothing else needs. Use `db_default` if a future change cannot afford it.
- A request with no `Content-Length` is a `411` rather than read to the end: Django would read nothing and
  "invalid JSON" would blame the client for the server's limitation (`backend/apps/mcp/AGENTS.md`, Gotchas). HTTP-level refusals are
  JSON-RPC error bodies with a `data.code` slug, not Django's HTML or DRF's `{"detail"}`, so a client
  parsing JSON-RPC never meets another shape. The kill switch's `404` is the one exception, a plain
  `{"detail"}` like any missing route.
- **Invalid arguments are an `isError` result from revision 2025-11-25 on, and `-32602` before it.** The
  brief asked for `-32602`, which is what revisions 2025-06-18 and 2025-03-26 say. Revisions 2025-11-25
  and 2026-07-28 moved input validation to *tool execution errors* because a JSON-RPC error never reaches
  the model and so it cannot correct itself; this was found when the responses were compared with the live
  specification. The protocol layer, which knows the era, sends the form that revision wants (`backend/apps/mcp/AGENTS.md`,
  "How a tool call is carried out"). An unknown tool, a missing tool name and `arguments` that are not an
  object remain `-32602` in every revision.
- Read tools **borrow the REST API's queryset builders, `FilterSet`, `SearchFilter` and serializers**
  instead of writing their own queries; the builders were extracted from the viewsets (`item_queryset()`
  and friends) so that REST and MCP call one function. A tool cannot drift from what the web app shows, and
  a test per tool compares the two. The cost is a little coupling from `apps/mcp` into the other apps'
  `api.py`, which is the point (`backend/apps/mcp/AGENTS.md`, "How the read tools stay equal to the REST API").
- Tool output is a **whitelist of fields** per tool, not the serializer's whole payload minus a few, so a
  field added to a serializer later reaches an assistant only when someone decides it should. Photo
  addresses and the cover are left out (they are session-only endpoints and the tools return no image
  bytes, so an address would only invite the assistant to try it); an item's photos are reported as
  `is_cover` and `caption`.
- The reference lists (committees, locations, conditions) default to a page of 50, the biggest allowed, so
  an assistant gets the whole short list in one call rather than a first page of 20 that it may not
  notice is incomplete; they hide switched-off rows unless asked, because an assistant picks ids from them
  for new work.
- Read tools need the read-only form of each permission (`loans.view` or `loans.view_all`), never the
  `*.manage` code the REST list also accepts, because a read-only key must be able to use every read tool
  and holds only the read-only codes (a guard test enforces this). A role that can list loans over REST
  only through `loans.manage` (without `loans.view` or `loans.view_all`) therefore cannot list them
  through MCP; every seeded role holds a view code alongside `manage`.
- A record found by number or by reference (`LN-00001`; any case, spacing or leading zeros) takes `id` or
  `reference`, and exactly one of them. The schema cannot say "exactly one of" without a top-level
  `oneOf`, which several model providers refuse in a tool's schema, so the handler checks and the
  description says so. A number too big for the database is "not found", not an error.
- A loan row in a list carries up to six of its lines (and `line_count`) because the items are usually
  what an assistant is asked about ("who has the stools?"); the rest, the return records and the contact
  details come with `get_loan`. Line ids are in both, since returns and approvals refer to a line.
- `list_stored_items` pages (20 a page, 50 at most) although the REST endpoint returns every row as a
  plain array: the stored set grows with every committee's history, and an assistant's context is the
  scarce thing. `get_dashboard_summary` is not paged and takes no arguments; its lists are the dashboard's
  own, short ones. `open_only` and `overdue_only` are "only these" switches: `false` means no filter,
  not "only the others".
- **The loan steps are the REST actions, narrowed.** `request_loan` and `cancel_loan` need `loans.request`
  *or* `loans.manage`, exactly as the REST `create` and `cancel` do (the brief said `loans.request`; staff who
  hold only `loans.manage` may request through REST, so they may here). `request_loan` does not take
  `issue_now` or `date_out`: recording a loan as already handed over is two steps for an assistant,
  `request_loan` then `issue_loan`, each of which the person can be asked about. Whether a call is
  `destructive` follows the owner's rule ("cancel, reject or change stock state"), so `approve_loan` (it
  reserves stock), `issue_loan` and `record_loan_return` are marked as well as `cancel_loan` and
  `reject_loan`; `request_loan` is not.
- **Arguments name ids with a suffix** (`committee_id`, `item_id`, `line_id`, `condition_id`), like the read
  tools' filters, and the tools look them up themselves rather than run the REST input serializers: an
  assistant gets "There is no item with the id 7. Use search_inventory to find item ids." instead of DRF's
  `Invalid pk "7" - object does not exist.` under a path that names a field the tool does not have. The
  limits that the REST serializers set (names, phone numbers, return remarks) are read from them
  (`field_limit`), so the two cannot drift; the free text DRF leaves unbounded (purpose, remarks, notes) is
  capped at 2,000 and 1,000 characters here. A guard test fails a write tool whose schema has a string
  without `maxLength`, a number without both limits, or an array without `maxItems`.
- **`reject_loan` and `cancel_loan` call it `reason`, the service's `note`** (`approve_loan` keeps `note`).
  Rejecting requires one (the schema refuses an empty string; a string of spaces reaches the service, which
  explains why it is needed); `cancel_loan` takes an optional one.
- **The storage steps follow the loan steps.** `request_storage_entry` does not take `record_now` or `date`
  (recording an entry as already done is `request_storage_entry` then `complete_storage_entry`), and
  `approve_storage_entry` is the one step besides the requests that is **not** `destructive`: it only agrees to
  the entry, and nothing counts towards what is stored until it is completed. `complete_storage_entry` is
  marked, because it is the step that changes the stock.
- **The people's guide is its own file and says what was and was not run.** `docs/mcp.md` is for committee
  members and OSC staff (and the administrators who help them), so it has no architecture in it; the `AGENTS.md` files
  stay the engineering record. The guide's tool tables, limits and status table are kept equal to `backend/apps/mcp/AGENTS.md`
  by hand (no test reads it). It names the clients that were actually run (the SDKs, the Inspector CLI,
  `curl`, the PowerShell line), the ones only checked against their own documentation (Claude Code's flags,
  VS Code's file) and the one not checked at all (Cursor's file: its documentation addresses redirected to
  another product's site, so the page could not be read), so a reader knows how far to trust each set of
  instructions.
- **The guide steers people to the safe form for each client**: VS Code's `inputs` prompt (key typed once,
  not in the file), Claude Code's `${NAME}` expansion if a project file is wanted, `read -rs` so a key is
  not in shell history, Cursor's global file rather than a project one, and never `--scope project`. A
  configuration file committed to a repository is a common way for a key to leak, so the advice is aimed
  there.
- **Operators cut a leaked key off through the service, not with SQL.** There is no administrator revoke
  (revoking is the owner's act), so `deploy/README.md` gives a shell loop over `revoke_token(token,
  token.user)` for a person's keys and, for when only the key string is known, a recipe that hashes it from
  a hidden `getpass` prompt and looks the row up by `token_hash` (an interactive shell, so the key is never
  on a command line, in an environment variable or in shell history). The rule that keys are revoked only
  through `services` holds and the key gets its `token.revoked` entry, at the cost of the entry naming the
  owner as the revoker, which the guide says. Deactivating a person is documented as a stop-gap, because
  reactivating them revives their keys.
- **"Recreate", not "restart".** `docker compose restart` does not re-read the environment, so for the two
  start-up settings the documents say `docker compose up -d`. An earlier version of `AGENTS.md` said "restart".
- **The README holds a short summary and one example, and links to the guide**, rather than a copy of it, so
  there is one place to keep current. The example uses the development address, which is what the README's
  other commands use.
- **The access key screens** (Profile page, Audit page) record their rules and the reasons for them together
  in `frontend/AGENTS.md`, "AI assistant access keys in the UI": a card on the Profile page rather than a page of its
  own, a key kept out of React Query by what the mutation returns, the reveal as a second stage of one
  `Modal`, the copy guard, rows rather than a table, and the limit enforced in the browser and the server.

- **Django serves the SPA on Cloud Run** (`SPA_DIST_DIR`, `apps/core/spa.py`), so the service is one container and
  there is no Caddy to run there. It is off by default, so the dev stack and the tests are unchanged. (It began
  as a second route beside a Caddy edge that was the specification; Caddy was removed on 15 Dec 2026 and this
  module is now the specification, see the bullet near the top.)
- **A small middleware with the directory in memory, not WhiteNoise.** WhiteNoise has no single-page-app
  fallback, adds `Access-Control-Allow-Origin: *` by default, redirects `/index.html`, and cannot derive a CSP
  from the HTML it serves; we would still have needed a middleware for the fallback and a second place for the
  headers. The directory is a few hundred kilobytes, so reading it once means a request never touches the file
  system, a client's path is only a dictionary key (no traversal to guard against, only to test), and the image
  can have a read-only file system. WhiteNoise still serves `/static/`.
- **The CSP hash is computed from the built page** rather than copied into settings, so a change to the
  pre-paint script cannot leave the Django and Caddy policies different without a failing test.
- **Compression is done once, at build time.** Static files are shipped as `.br` and `.gz` (brotli is the better
  of the two, gzip is the fallback). API responses are **not** compressed, which differs from Caddy
  (`encode zstd gzip`): they are small (25 rows a page), Cloud Run does not compress for us, and compressing
  dynamic responses that can carry a secret (the one-time access key, never cached) is the BREACH situation.
  If bandwidth ever matters, Django's `GZipMiddleware` (which adds random padding against BREACH) is the way, not
  a proxy default.
- **A missing `/assets/` or `/brand/` file is a `404`**, where Caddy's `try_files {path} /index.html` would answer
  HTML with a year-long `immutable` header (a tab left open across a release asking for a retired hashed
  chunk would be told to cache an HTML page as JavaScript for a year). Everything else unknown is the shell.
- **Cloud SQL is named with separate `DB_*` variables, not a URL.** Cloud Run injects a secret as a whole
  environment variable and cannot splice it into another one, so a `DATABASE_URL` would have to be assembled
  elsewhere with the password percent-encoded and then live in a plain value that a log line or an error report
  could print. Separate variables keep the password a secret and out of anything shaped like a URL, and need no
  encoding. Compose is untouched (`DATABASE_URL` still works exactly as before); setting both is an error, because
  silently preferring one would be a guess about which database a deployment uses.
- **Each worker process decodes one photo at a time** (`apps/inventory/images.py`, a lock), so a worker's memory
  depends on the photo and not on how many threads it runs. It is what lets the Cloud Run image use threads
  (`gthread`) and still fit a worst-case 40 megapixel decode in the instance; it also keeps
  `warnings.catch_warnings()`, which changes process-wide state, from being entered by two threads at once.
  Compose's sync workers already did one at a time, so nothing changes there; a waiting upload costs a second.
- **An unknown API path is Django's HTML 404, not JSON.** Checked while building this (it was said to be JSON): it
  never was, and nothing depends on it, so it was left alone. The rule that matters is that it is a 404 and not
  the shell.
- **The backend's prefixes are reserved by a test, not by a deny list that could be forgotten**: every route in
  the URL configuration must classify as the backend's, so a new top-level route fails the suite until it moves
  under `/api` (or the list is extended on purpose).
- **One application image for Cloud Run, and Compose is left as it was** (at the time; the production Compose stack was removed on 15 Dec 2026). Django serves the SPA (`backend/apps/core/AGENTS.md`),
  so there is no Caddy and no second container, and the web service, the `migrate` job and the `worker` job run
  the same image with different commands. The Compose Dockerfiles, `compose.yaml`, `compose.prod.yaml` and the
  Caddyfile are untouched, so the self-hosted route keeps working and its Caddyfile stays the specification of
  the headers. The cost is that the SPA's headers now exist twice; a test ties the one value that could drift
  (the CSP hash) to the Caddyfile.
- **The image runs as uid 10001 on a read-only application directory, with `HOME=/tmp`.** Cloud Run's root
  file system is writable but is memory, so a stray write costs RAM and vanishes; making `/app` unwritable turns
  a forgotten `MEDIA_BACKEND=gcs` into an immediate, visible `Permission denied`. `collectstatic` (with a
  throwaway SQLite URL, before `SPA_DIST_DIR` is set) and `compileall` run at build time, so nothing is written
  at start-up and a cold start is as quick as it can be.
- **gunicorn settings live in a Python file**, `deploy/gcp/gunicorn.conf.py`, not a long command line: the
  numbers need arithmetic and validation (`PORT`, `WEB_CONCURRENCY` and so on stop start-up with a message when
  they are not whole numbers in range) and the reasons belong next to them. The image's own default is 2 workers
  with 4 threads each (8 concurrent requests, so Cloud Run's concurrency should be set to 8; Terraform's default
  is 1 x 2 for the small database tier, see the next bullets), `gthread` so a slow photo upload does not
  hold a whole worker, 120 s worker timeout, a graceful stop of 8 s because Cloud Run's SIGKILL comes 10 s after
  SIGTERM, `max_requests` 1000 with jitter as a guard against slow growth after big decodes,
  `forwarded_allow_ips="*"` because Cloud Run's front end is the only peer and sets `X-Forwarded-Proto`, no
  control socket.
- **Where the memory goes sets the defaults, not a guess.** Measured: three simultaneous worst-case uploads
  peaked at about 840 MB in a 1 GiB container, matching the 850 MB the arithmetic gives (2 workers, one decode
  each at a time, 350 MB per decode, 75 MB base). 1 GiB is the floor and 2 GiB the recommendation.
- **Database connections are budgeted, not left to chance** (a pool changes `threads` to `min(pool, threads)`, below). An instance holds at most `workers x threads`
  (8 at the image's 2 x 4, 2 at Terraform's default 1 x 2), and Cloud SQL's smaller tiers allow 25 (db-f1-micro),
  50 (db-g1-small) and 100 (3.75 GB and up), so `2 (revisions) x max_instances x workers x threads + 2 (jobs) + 10
  (headroom)` must stay under the tier's limit: at 2 x 4, at most 2 instances on g1-small, 5 on a 3.75 GB machine
  and none on f1-micro; at 1 x 2, 3 on f1-micro (24 of 25), 9 on g1-small and 22 on a 3.75 GB machine. Whatever
  sets Cloud Run's maximum instances must respect it.
- **The connection budget counts two revisions, because a release runs two.** Cloud Run's `max_instance_count` is
  per revision, and the pipeline deliberately stages the candidate beside the revision that serves, then moves
  traffic, while the old revision's instances linger until Cloud Run retires them. Django closes a connection
  only when a request starts or ends on its thread (`CONN_MAX_AGE` is checked then), so an instance that has
  stopped getting requests still holds all it opened; under steady load both revisions can be full at once
  and the new instances would fail with `too many connections` (a `500`) in the deploy window, while a budget
  that counted one revision passed. `local.overlapping_revisions = 2` (`locals.tf`) is in the formula, which cut
  the default `max_instances` from 4 to 2 (two instances of 8 concurrent requests suit a few dozen people, and
  a bigger tier is the way to more). The alternative, `DB_CONN_MAX_AGE=0` so an idle instance holds nothing,
  would have cost a new connection (a PostgreSQL process) on every request all the time to fix a window that
  lasts minutes. The tests refuse a budget that only fits one revision and pass the exact limit. (The default
  tier later became db-f1-micro, 25 connections, and the defaults moved with it to 1 worker x 2 threads and 3
  instances: 2 x 3 x 2 + 12 = 24.)
- **An optional database connection pool, off by default (15 Dec 2026).** On a 25-connection tier the budget is
  `2 x max_instances x workers x threads + 12`, so the connections, not the CPU, set how many requests an instance may
  take at once (1 worker x 2 threads x 3 instances = 24 of 25). Most of what a thread does uses no connection, so
  Django's own `OPTIONS["pool"]` (psycopg_pool) is available as `DB_POOL_MAX_SIZE`, one pool in each gunicorn worker,
  and Terraform's `database_pool_size` (default **0**, so a default plan, its environment and its budget are
  identical to before) sets it on the web service only. The budget then counts `min(pool, threads)` per worker:
  its **maximum**, not an average, because the pool's maintenance runs in background threads and Cloud Run does not
  give an instance CPU between requests (not verified on Cloud Run: it is the documented model, and the budget
  does not depend on it being otherwise). Choices: `min_size` 0, `max_idle` 60 s (best effort), `max_lifetime` 30 min,
  `timeout` 10 s then a 503 with `Retry-After` in the API's (or JSON-RPC's) error shape, `CONN_MAX_AGE` 0 (Django
  insists; start-up refuses a non-zero `DB_CONN_MAX_AGE`), a streamed photo gives its connection back before the
  body is sent, and two settings that differ from the library's: our own `check` (psycopg_pool's finds dead
  connections one at a time and backs off 0, 1, 2, 4 s between them: after the server killed 4 connections the
  first request took 6.5 s, and with 8 it failed after 10 s although live replacements were coming; ours tests the
  whole pool at once: 0.01 s) and `reconnect_timeout` 10 s (the library's 300 s kept a failed reconnect pending
  after a 40 s outage: the first success came 22 s after the database was back, against immediately). Rejected:
  `DB_CONN_MAX_AGE=0` alone (a connection set up per request), PgBouncer or the Cloud SQL managed pool (a new
  moving part and a new bill for a tier this small), and counting the pool at its average (not safe for an old
  revision's idle instances). **Not verified:** anything on Cloud Run or Cloud SQL (CPU throttling of the pool's
  threads, the connector dropping idle connections, whether a check on a dead unix-socket connection can hang
  rather than fail fast, which the non-pool health check shares); the pool was run with real PostgreSQL
  connections under real gunicorn (`apps/core/tests/test_db_pool.py`) and the production image started with it on and
  passed `smoke.sh`. Recommended first step: `database_pool_size` equal to `gunicorn_threads` (no budget change),
  then lower it and raise the threads.
- **`/api/health` beside `/healthz`**, not instead of it, because of Cloud Run's reserved `z` paths (`deploy/gcp/AGENTS.md`,
  Gotchas). It is the same view, so there is nothing to keep in step.
- **The probe paths are exempt from the `Host` check, in code, rather than the probe being given a `Host`.** The
  alternatives were an `http_headers` `Host` override in Terraform (not documented as supported by Cloud Run, and
  silently ignored if it is not) and `ALLOWED_HOSTS=*` (which would drop host validation for every route).
  A middleware that answers three exact paths, whose views read nothing from the request, removes the unknown
  without weakening anything else, and works the same behind Caddy, Compose and Cloud Run.
- **`/api/live` beside `/api/health`: the liveness probe has its own path.** The first design had the liveness
  probe ask `/` (the SPA shell: served from memory, no database). Verifying the pipeline showed that it answers
  `400` for a `Host` that is not in `ALLOWED_HOSTS`, as every non-probe path does, so a probe `Host` other than
  the service's own (undocumented by Cloud Run) would have failed it on a healthy instance. `/api/live` is a view
  that returns `{"status": "ok"}` and asks nothing, exempt like the other two; `/api/health` stays the startup
  probe because it must prove the database connection works.
- **API responses are not compressed** (the SPA's files are, ahead of time): the API's bodies are small, Cloud
  Run does not compress for you, and compressing a response that reflects a secret next to attacker-influenced
  text (the one-time access key shown at creation) invites BREACH, so there is no gain worth that risk. Caddy
  does compress the API; that difference is deliberate.
- **`smoke.sh` is POSIX `sh` plus `curl`**, stops at the first failure with what was expected and what came back
  (and the response headers), waits for a cold start (`SMOKE_WAIT_SECONDS`, default 60), and takes one optional
  extra header (`SMOKE_HEADER`) so the same script can reach a private service with an identity token or a
  plain-HTTP container with `X-Forwarded-Proto: https`. It is shellcheck clean (default severity), and was
  checked to fail against the API alone and against Vite, each at the check that should catch it.
- **Overlapping worker passes are made safe in the database, not by running only one.** Cloud Scheduler starts a
  pass every minute whatever the last one is doing and Cloud Run retries failed tasks, so a "never more than one
  worker" rule would need something outside the application to enforce it. Row locks with `SKIP LOCKED` (the
  message row; the `JobRun` row) need nothing else, work the same with the Compose worker, and never make a
  pass wait. An advisory lock per job would also work; the row is already there and already holds the state.
- **Email delivery is at-least-once**, not at-most-once. A claim that was committed before sending (a `sending`
  status) would stop a repeat, but a process killed in between would then lose the message unless something
  swept stale claims. A duplicate loan reminder is the lesser harm, and the window is only a kill between the
  mail server's answer and the commit.
- **`--once` is red when a job or the delivery step raised, green when a mail server merely said no.** Cloud
  Run and Cloud Scheduler read the exit status, not the logs: a pass that logged an exception and exited 0
  would be green for ever while no mail went out. A refused
  message has its own bookkeeping (attempts, back-off, `failed`), so it does not fail the Cloud Run execution;
  a bug or a lost database does. A job that raised counts as having had its turn (it is tried again at its
  interval), so a retried task does not run it a second time straight away.
- **A migration guard in a test, not a review checklist.** A migration that the previous release cannot live with
  (a removed column, or a new `NOT NULL` column with no database default) is invisible in review and only shows
  as `500`s during a deploy, so the common cases are caught by `test_migration_safety.py`. It reads the migration
  files with `ast` (no database, milliseconds) and uses an **allow list**: only `CreateModel`, the index
  operations, `RemoveConstraint` and the no-SQL option operations pass untouched, and `AddField` passes when the
  column is nullable, has a `db_default` or is a many-to-many; everything else, including an operation it has
  never heard of, needs a `# deploy-safe: <reason>` line. The marker is per file and must carry a reason (15
  characters or more) so that it reads as a decision rather than a switch. It deliberately does not try to
  work out what an `AlterField` changed (that needs the previous model state): it asks a person to look.
  The existing migrations are grandfathered by name rather than edited, because they were never deployed and
  rewriting history would only hide the example the rule came from (`audit` 0002 added `via` as `NOT NULL` with a
  Python default, so the previous release could not write an audit entry once it was applied).
- **Terraform is applied by an operator, and one module covers the whole project** (`deploy/gcp/terraform/`):
  the infrastructure changes rarely, needs broader rights than a pipeline should hold, and keeps its state
  (which holds the generated secrets) in a private, versioned bucket the operator creates first. The pipeline
  holds only deploy rights. Provider versions are pinned in a committed lock file for five platforms.
- **The database is public-addressed but closed, with no VPC.** Public IPv4 with no authorised networks and the
  Cloud SQL connector as the only way in, rather than a private IP with a VPC connector or Direct VPC egress:
  nothing to run or pay for, and no more reachable. `ssl_mode` is `ENCRYPTED_ONLY`; `connector_enforcement`
  defaults to `NOT_REQUIRED` because Google does not say Cloud Run's built-in connection works with
  `REQUIRED` (try it after the first deploy). Enterprise edition is set explicitly because PostgreSQL 16 and
  later default to Enterprise Plus, which refuses the shared-core and `db-custom-*` tiers.
- **The default database tier is the cheapest, `db-f1-micro`, and says so** (the owner asked for it; it was
  `db-g1-small` before). It is shared-core, 0.6 GB, 25 connections and outside the SLA by Google's own
  description, so a plan prints a warning (a `check` block) rather than pretending. Its 25 connections do not
  carry even one instance of the image's own 2 workers x 4 threads (2 x 1 x 8 + 12 = 28), so the module's
  defaults changed with the tier rather than leave a default plan that is refused: 1 worker x 2 threads and
  `max_instances` 3 (24 of 25). That costs request concurrency (2 an instance, 6 across the three, against 16
  before): fine for a handful of people, and the owner raises the tier (one variable) before anything else. The
  memory default stays 2Gi although one worker needs far less (445 MB at the worst case, so 1Gi would do): that
  is a cost choice for the owner, not a limit. Whether Cloud SQL's shared-core tiers take PostgreSQL 18, and
  whether point-in-time recovery and the final backup work on them, is not verified against Google.
- **PostgreSQL 18 everywhere** (the owner asked for it): `database_version` `POSTGRES_18` (since 15 Dec 2026 a fixed
  local in `settings.tf`, no longer a variable; Cloud SQL made 18
  generally available in December 2025), `postgres:18-alpine` in the Compose file (so development and CI
  run what Cloud SQL runs; `compose.prod.yaml`, which `test_tool_pins.py` once required to agree, was removed on 15 Dec 2026). The 18
  image changed where it keeps its data, see the gotcha in the root `AGENTS.md`, Gotchas that apply everywhere; an existing Compose stack needs a dump
  and a restore (the old `deploy/README.md`, section 5, since removed), as any PostgreSQL major version does.
- **The Microsoft secret is a container plus a placeholder version.** The real value never enters Terraform or
  its state. The container alone would leave the first revision unable to start, so a non-credential
  placeholder is version 1, with a variable to remove it. All secret references use `latest` (Google
  recommends pinning for environment variables): the hand-added secret's version is unknown to Terraform, and
  `latest` keeps a rollback working across a rotation. The price, written into the guides: **a rotation does not
  change the service's definition, so nothing replaces the running instances by itself, and the Deploy workflow
  run again on the live commit (same image tag, same settings) may create no revision either**, which is not
  tried against a real project. The guides therefore tell the operator to check that a revision newer than the
  rotation exists and has the traffic, and if not to push a commit that changes a file the workflow does not
  ignore (a new SHA is a new image tag); they do not promise that an empty commit works (the path filter).
- **Terraform leaves traffic to the pipeline** (`ignore_changes` on `traffic` and the image), so a rollback
  with `update-traffic` survives an apply. The price: a Terraform change to the service takes effect only when
  the Deploy workflow next runs.
- **The addresses are computed, not read back.** A Cloud Run service's address is predictable (name, project
  number, region), so `PUBLIC_BASE_URL`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` are set on the service
  without it referring to its own `uri` (a dependency cycle). `ALLOWED_HOSTS` lists exact names, including
  the candidate tag's address, rather than `.run.app`.
- **Plan-time checks refuse what would only break under load or at 2 a.m.**: more instances than the
  database tier's `max_connections` allows, memory below what the workers' worst-case photo decode needs, a
  tag address too long for a DNS label, an edition the tier cannot use. They are `precondition`s on the resource
  they protect, so a plan fails with the reason.
- **Workload Identity: repository, branch and environment must all hold.** The provider's attribute condition
  ANDs the repository (and its numeric ID, when `github_repository_id` is set), `ref == refs/heads/main` and
  `environment == production`, rather than accepting either the branch or the environment: an
  environment on another branch would otherwise get through, and the environment is what carries GitHub's
  approval rules. Either can be set to `null`, but not both. The deployer gets `run.developer` (not `admin`,
  which adds `setIamPolicy`) on each resource, and no secret, SQL, storage or scheduler role.
- **The repository's numeric ID is recommended, not required: a plan warns while it is unset.** A name can be
  reused (a renamed or deleted repository's old name can be created again, and that repository can push to its
  own `main` and name the `production` environment, which GitHub creates on first use, satisfying every other
  part of the condition), but a number cannot. It is a `check "workload_identity_pins_the_repository_id"`, not
  a required variable, because the ID cannot be asked for before the repository exists and a refusal would
  block the bootstrap of a project whose repository is still being made; `terraform.tfvars.example` lists it
  with the required settings (its placeholder fails the digits-only validation, so an unedited copy cannot
  plan) and the guide has the `gh api` command. The condition does not pin the workflow file
  (`job_workflow_ref`), so any workflow that lands on `main` can use the environment: that is what branch
  protection and the environment's required reviewers are for (`deploy/gcp/README.md`, section 11).
- **Workload Identity pool and provider IDs follow Google's documented rules, with one deliberate caution.** Google's
  documentation (the IAM guide "Manage workload identity pools and providers" and the REST reference) says 4 to 32
  lower-case letters, digits and hyphens and that the prefix `gcp-` is reserved and "can't be used"; it says nothing
  of the first and last character for ordinary pools, and says "start and end with an alphanumeric character" for
  the TRUST_DOMAIN pools that managed identities need. The variables therefore refuse `gcp-` (a plan error with a
  message, rather than the provider's terser one at apply) and require a letter or digit at both ends. They used to
  require a **letter** first, which refused IDs such as `1github` that no document rules out; that was
  loosened, and the hyphen-at-the-ends rule kept because the one place Google states it, it states it that way.
- **Email from Google Cloud goes through Amazon SES's SMTP interface, not Microsoft Graph** (the owner asked, on 15
  Dec 2026, for "Amazon SES instead of the Microsoft mail API"). The `smtp` transport already existed, so there is
  **no new code**: Terraform's `email_transport` (default `graph`, so nothing changes for anyone else; both the
  input and Graph itself were removed later the same day, see the next bullet) selects it
  and adds `smtp_host`, `smtp_port` (now fixed in `settings.tf`), `smtp_username` and a fourth secret, `NAME-smtp-password`, filled by hand
  like the Microsoft one (the SES SMTP password is *derived* from an IAM user's secret access key and is
  Region-specific, so it is not the IAM secret itself, and the real value never enters Terraform's state). The
  reasons for SMTP over SES's own API: no new library or request signing to write, test and keep current, the same
  delivery, quotas and price, and the same transport the development stack already runs against Mailpit. Graph
  needed an Entra application permission (`Mail.Send`) consented by a tenant administrator, which is a dependency
  on the university's IT that SES does not have, and Microsoft sign-in is unaffected either way (it needs only
  user consent). Sending as `logistics@ntusu.org` needs the domain verified in SES (Easy DKIM CNAMEs in the DNS
  zone; DKIM alignment is what makes DMARC pass) and the account out of SES's sandbox (a request AWS reviews),
  until which SES refuses any recipient that is not itself verified. Not built: a custom MAIL FROM domain (SPF
  alignment: DKIM alignment already satisfies DMARC), SES's own bounce and complaint handling (an SNS topic and
  a suppression-list consumer), and a native `ses` transport.
- **The Microsoft Graph mail transport was removed (the owner's decision, 15 Dec 2026), and with it Terraform's
  `email_transport`.** The owner sends through SMTP (Amazon SES) and does not use Graph, so keeping it meant a
  second code path nothing ran, an Entra application permission (`Mail.Send`, which can send as any mailbox in the
  tenant) that no one should hold unused, and a setting (`EMAIL_TRANSPORT`) whose wrong value fails only when the
  first message is sent. Now `EMAIL_TRANSPORT` accepts `console` and `smtp`; with `DEBUG` off any other value,
  `graph` included, stops start-up with a message that says what replaced it (in development it is left to
  `get_transport`, which refuses each message with the same words). Terraform fixes `EMAIL_TRANSPORT=smtp`, so the
  Graph-only environment, validations and test runs went, and `smtp_host`, which used to be required only for
  `smtp`, became a required input (the application's own default, `mailpit`, is a development host). Microsoft
  **sign-in** is untouched: it keeps `MS_TENANT_ID`, `MS_CLIENT_ID` and the client secret, which mail never needed
  beyond Graph. An operator who granted `Mail.Send` earlier removes it (`deploy/gcp/README.md`, section 1.4). The
  bullet above is left as the record of why SES was chosen. The 20-second figure the guides gave for a hung mail
  server was the Graph request's; the SMTP connection's own timeout is also 20 seconds (`MAILERS` in
  `backend/config/settings.py`), but it applies to each step of the conversation, not to the whole message.
- **The web service and the jobs run as different service accounts, and each gets only the secrets it uses**
  (15 Dec 2026). One account read all four secrets for all three workloads, so a compromise of the web service,
  the one workload the internet reaches, could read the SMTP password it never needs, and a job could read the
  Microsoft client secret it never needs. Worked out from the code: Django needs `SECRET_KEY` and the database
  password everywhere; `MS_CLIENT_SECRET` is read only by Microsoft sign-in (`apps/accounts/microsoft.py`, web
  requests); `SMTP_PASSWORD` is used only to deliver mail, which only the worker does (`deliver_pending`; the web
  service queues and, with `worker_on_demand`, asks Cloud Run to start the job). So the web service gets three
  (no SMTP password), the worker job three (no Microsoft secret) and `migrate` two. No start-up check had to be
  loosened: settings default both optional secrets to blank. The grant is what matters, not the variable, so
  there are two accounts (`NAME-run` for the service, kept under its old Terraform name so it is not replaced,
  and the new `NAME-jobs`), each granted `secretAccessor` on its own secrets, `cloudsql.client`, and the photo
  bucket role (the jobs' for one-off commands such as `prune_item_images`, which run as the worker job). The
  `migrate` job shares the worker's account and so could read the SMTP password through the API although it is
  not given it; a third account was judged not worth it, as the job is not reachable from outside.
- **Forty-three settings became fixed locals, in `settings.tf`, instead of inputs** (the owner's decision, 15 Dec 2026).
  `variables.tf` had 79 inputs, and most nobody would ever set: the cleanup policy numbers, every Cloud SQL
  backup and maintenance setting, the probe paths, the job timeouts, the branch that may deploy. Each was a
  value the guides had to document, the tests had to override to prove its validation, and a variable file could
  contradict (the probe paths that the application answers, the request timeout that must not undercut
  gunicorn's, a disk limit below the disk). Now they are locals with a comment each, the validations that could
  no longer fail are gone (the edition against the availability type, the disk limit against the disk, the tag
  length against the service name, "a branch or an environment", the ID rules of a provider ID that is a
  constant), and the combinations that stay real are kept: the edition against the tier (ENTERPRISE cannot run a
  `db-perf-optimized-*` tier, and the module does not know the connection limit of a tier it does not list), and
  the ones the contract test now holds to the code (the probe paths, request timeout against gunicorn's). To
  change one is to edit the local and apply. The same change set `artifact_keep_count` to 5 (it was 20): each
  deploy pushes one image, and five is as many deploys as anyone would roll back to. Two of the forty-four were
  not made fixed as asked: `workload_identity_pool_id` stays an input, because pool IDs are unique across a
  project and the module creates the pool, so a second deployment in the same project needs a pool of its own (the
  provider's ID, inside the pool, did become fixed). `allow_public_access` was always to stay. What was left
  without a test: the `max_connections` flag branch of `database_flags` (a local cannot be overridden in a
  `terraform test`), kept because the "tier I do not know" refusal points at it.
- **The worker is started on demand, and the schedule becomes a safety net** (the owner asked for mail that is
  faster and cheaper than a pass every minute). Options weighed: merge the worker into the web service (always-on
  CPU, about $63 to $70 a month for the service alone); send inside the web request (1 to 3 seconds, but a slow
  mail server then stalls the person's request); Cloud Tasks into a new authenticated endpoint (most to build and
  to secure); only slow the schedule (no code, but mail up to the interval late); and **start the job after the
  commit** (chosen: mail in about 5 to 15 seconds, the person waits only for one call of a fraction of a second,
  about $1 a month, and the code reuses the job and its overlap safety, adding one IAM grant on one job and one
  setting). Off by default (`worker_on_demand = false`) because it has not been run against Google. A failed
  call is harmless by design: the scheduled pass (the default every minute, or `*/15 * * * *` with this on) sends
  the mail. The call is synchronous with a 2-second timeout, not a thread, because Cloud Run gives a request CPU
  only while it is being served.
- **The worker schedule is on by default** even though the worker job cannot run the placeholder image: a
  forgotten "paused" flag would silently stop all email, while a few failed executions before the first deploy
  are visible and harmless.
- **Email queued before the SMTP login is real is lost, so the order of the first deploy matters** (found by an
  independent review before the first apply). With `EMAIL_TRANSPORT=smtp`, a blank `SMTP_USER` makes Django
  connect without logging in (`username: SMTP_USER or None`, `backend/config/settings.py`) and a placeholder
  password makes the login fail; either way the server refuses each message, each refusal is a `TransportError`,
  and after six attempts the row is `failed` for good. The Terraform description used to say "email stays off";
  it does not. The defence is ordering and a refusal: nothing can queue mail before somebody signs in (Microsoft
  sign-in is the only way in, and the Deploy workflow is skipped until the repository variables are set), so
  the real SMTP password goes into Secret Manager straight after the first apply, **the repository variables are
  set last**, and `smtp_secret_placeholder = false` is refused while `smtp_username` is blank.
- **Monitoring is opt-in (`alert_email`) and is enabled after the first deploy.** Nothing in the first design
  watched the deployment: a failed worker run, an email that failed for good and a site that stopped answering
  were all silent. `monitoring.tf` adds an uptime check on `/api/health` (it asks the database, from several
  places, every five minutes) and three alert policies, emailed to one address. It stays off until the address is
  set because, before the first deploy, the placeholder worker image fails every scheduled run and a custom
  domain's certificate can take a day, so every alert would be noise. A billing budget is **not** included: it
  needs rights on the billing account that the account applying the module may not have, and it was declined.
  The metric and resource types were checked against Google's own metric descriptors; the filters have not been
  run against a project.
- **One instance of one worker with four threads is a supported setting** (`gunicorn_workers = 1`,
  `gunicorn_threads = 4`, `max_instances = 1`; the module's defaults are unchanged, so the tests and this
  file's numbers for them still hold). A review pointed out that on db-f1-micro
  the defaults give each instance only two concurrent requests while Django serves every asset itself, so one page
  load can start extra instances. One instance with four threads takes four requests at once, never scales out on
  a page load, and holds 2 x 1 x 4 + 12 = 20 of the 25 connections during a release. The price is no second
  instance if that one crashes (Cloud Run starts another) and no more than four requests at a time.
- **Django keeps serving the SPA's static files** (the owner considered a CDN, a public bucket and doing nothing
  and chose to leave it). The files are compressed at build time, immutable for a year and held in memory, so a
  first visit costs a few dozen small requests and a later one almost none, and the photos must stay behind the
  API anyway. A Google load balancer with Cloud CDN and a backend bucket is the clean upgrade (about $18 a month
  from Google's list prices, not re-checked; it also replaces the preview-only domain mapping, and moving to it is
  a DNS change); a public bucket on another origin was rejected because it would change the build, the
  Content-Security-Policy and CORS and break the "one address, nothing public" design. Firebase Hosting in front
  was ruled out: it removes every cookie except `__session` from requests it forwards to Cloud Run, which would
  break the session and CSRF cookies.
- **Deploys are gated by GitHub, and where it cannot gate them the mitigation is who may write.** Branch protection
  and required reviewers on the `production` environment are what hold a deploy back. On a plan or repository
  visibility where they are unavailable (the REST API answers `403`, "Upgrade to GitHub Pro or make this
  repository public"), anyone with write access can push to `main` and run code that deploys as the deployer and,
  through the application, reads the database, the secrets and the photos, so write access must be kept to people
  who may deploy. An environment without reviewers protects nothing, and whether a private repository's OIDC token
  carries the `environment` claim on every plan is not known, so `github_environment = null` removes it from the
  Workload Identity condition (the branch and the repository, by name and numeric ID, still must match). If a
  deploy is refused on the environment, the workflow's `environment: production` is the next thing to look at.
  Private repositories on the Free plan also get a limited number of Actions minutes, and this CI runs seven or
  more jobs per push.
- **The rollout is one script, not a column of workflow steps.** `deploy/gcp/release.sh` holds the sequence, the
  checks and the rollback, because that logic (migrate fails: nothing deployed; smoke fails: traffic does not
  move; the live check fails: traffic goes back) is exactly what has to be proved, and workflow YAML can only be
  proved by running it for real. As a script it runs against a fake `gcloud` in seconds, is shellchecked, and an
  operator can run it by hand with the same variables. The workflow keeps what only it can do: authentication,
  the image build and the summary.
- **`gcloud run services update`, not `gcloud run deploy`.** `deploy` may offer to set `--allow-unauthenticated`
  and rewrite the service's IAM policy, a right the deployer deliberately does not have (`run.developer`, not
  `admin`), and it can build from source. `update` changes the image and the revision and nothing else, which is
  also the only thing Terraform lets the pipeline own.
- **The candidate is smoke-tested twice**: at its tagged address before it has any traffic, and at the live
  address after the move. The first protects users; the second proves the promotion itself and has an automatic
  rollback (traffic back to what served before). A check of the live address alone would let users meet a bad
  revision first.
- **A cancelled release rolls back until the live check has passed, and not after.** Left alone, a cancel (a
  person pressing Cancel, or the runner shutting down) ends the script where it stands, and between the traffic
  move and the live check that leaves users on a revision nobody has verified: the very state the two smoke tests
  exist to prevent. So the signals are trapped and `finish` restores traffic while `unverified` is set. The line
  is drawn at the live check rather than at the end of the script because the worker update (step 7) is the one
  step after it, and rolling a verified service back for a half-updated job would trade a small, safe lag for a
  needless rollback. Not built: handling SIGKILL (impossible in a shell), or a separate watchdog (a Cloud Run job
  or Scheduler entry that restores traffic if a release never finishes), which would be the next step if a killed
  run ever matters.
- **The worker job is updated last.** The worker shares the database with the service, so it must not run newer
  code until the service has been proved on it; if the update fails, the new revision is already serving and the
  run is red with the worker one release behind (the next push, or the rollback command, sorts it out). Updating
  it first would send mail from code the smoke test had not passed.
- **Image tag = the commit's full SHA, built once per run, with `provenance: false`.** The tag says what is
  running, a re-run of the same commit pushes the same tag, and Cloud Run takes one plain manifest (an
  attestation index beside it is useless there and cannot be `load`ed into the CI image job).
- **Workload Identity Federation with repository variables, no secrets**: nothing to rotate or leak, the
  short-lived token exists only inside the deploy job (`id-token: write` there and nowhere else), and Google
  checks the repository, the branch and the environment. The settings are variables because none is secret and
  Terraform's output prints them in the form GitHub takes.
- **Actions are pinned to a major tag, not a commit SHA.** A SHA resists a moved tag but cannot be read and is only
  as good as whoever updates it; with Dependabot proposing every bump and the third-party set limited to
  `actions/*`, `docker/*`, `google-github-actions/*`, `hashicorp/*` and `astral-sh/*` (publishers with their own
  release controls), a major tag was judged the right weight for an internal tool. Pinning to SHAs is a later
  hardening if the policy changes; Dependabot can maintain them.
- **The Cloud Run image's base images are pinned by digest; the Compose images are not.** `deploy/gcp/Dockerfile`
  names `node:24-alpine@sha256:...` and `python:3.13-slim-bookworm@sha256:...` literally (the multi-platform
  index digests), and uses one `python-base` stage for both the `venv` and the `runtime` stage. The image
  that is deployed on every push to `main` is therefore rebuilt from the layers CI tested, not from whatever a
  tag has moved to, and Dependabot (which cannot resolve a tag built from an `ARG`) can see the lines and
  propose the bumps as a weekly grouped pull request that CI runs against. The cost is that churn (one grouped
  docker pull request a week for the whole repository), which was judged right for the one image that ships
  without a person looking. `backend/Dockerfile` and `frontend/Dockerfile` keep their `ARG` version tags: they
  are the Compose builds (the self-hosted route and development), which nothing deploys automatically and
  which this work was told to leave as they were. The `uv` image is pinned by version, not by digest, and as a
  `FROM ghcr.io/astral-sh/uv:<version> AS uv` stage of each of those two Dockerfiles (`COPY --from=uv`), **not** as
  `COPY --from=ghcr.io/astral-sh/uv:<version>`: Dependabot's docker parser reads `FROM` lines only, so the version
  written in a `COPY` was frozen. Both Dockerfiles name the same version and `test_tool_pins.py` keeps them
  equal and fails any `COPY --from=` that names an image instead of a stage.
- **The deploy job skips when unconfigured, with a notice job to say so**, rather than failing: the workflow can
  be merged before the Google Cloud side exists, a forgotten variable is then a red run (not a silent skip), and
  the summary says which of the two it is.
- **`paths-ignore` on the push trigger only (Markdown, `docs/`, Dependabot's file).** A pull request always runs
  CI whatever it touches, so a docs-only change is still checked before merge; its merge needs no deploy.
  Terraform and `deploy/gcp/` are deliberately **not** ignored: a Terraform change to the service reaches users
  only at the next deploy.
- **No private-service support in the pipeline, and a plan says so.** `smoke.sh` runs from the runner against the
  public address. With `allow_public_access = false` (no `allUsers` invoker) every smoke test would be answered
  `403`, so no release would ever go live; a `check "the_pipeline_needs_a_public_service"` makes every plan warn
  about it (a warning, not a validation error: an organisation policy that restricts sharing to one domain
  refuses `allUsers`, and `false` is then the only way past it, so a refusal would take that route away). It was
  not built because the parts that decide whether it works could not be tried without a real project: the smoke
  test would need an identity token and the deployer `roles/run.invoker`, Cloud Run documents that the audience
  stays the service URL even for a tag and that `X-Serverless-Authorization` carries the token, but the auth
  action documents its ID tokens as lasting ten minutes (a release can take longer, so `release.sh` would make
  one per smoke test, and the deploy account would need to be allowed to make tokens for itself), and a private
  service has no way for people to reach it without something such as Identity-Aware Proxy in front.
- **Tool versions have one home that Dependabot reads, and nothing else types them.** The Terraform version used
  to be typed in `ci.yml` and in the image of the guides' commands, with actionlint and ShellCheck pinned inside
  workflow `run:` lines and the CI PostgreSQL in `services:` keys: none of which Dependabot reads (its
  documentation says `docker://` references are unsupported and is silent on `services:` and `container:`), so
  each stayed where it was put while everything else moved. The alternatives weighed: (a) leave them hand-pinned
  and add a reminder (it is the status quo that drifted); (b) point a Dependabot `docker` entry at
  `.github/workflows/` (its source scans any YAML for `image:` keys, as it does for Kubernetes manifests, but the
  documentation does not promise it for workflows, so it could stop at any release); (c) a Dockerfile of `FROM ... AS tool` lines, which is the documented `docker` ecosystem
  case. (c) was built: `.github/ci-tools/Dockerfile`, with `image.sh` to print an image or a tag from it (a
  Dockerfile is not something a workflow can read, and `docker build --target` would build a pointless image
  just to find a name). It has its own Dependabot entry and pull request so that a Terraform minor is judged by
  the Terraform checks, not bundled with a Python base image. PostgreSQL could not use that file (a `services:`
  image cannot be a variable), so CI starts the development stack's `db` service instead: the version is
  `compose.yaml`'s, which the `docker-compose` entry already updates, and development, CI and (by the test)
  production name one image. A Terraform bump still has to satisfy `required_version`, which is a range: the test
  fails the Dependabot pull request if it does not. `test_tool_pins.py` is what keeps all of this true.
- **A stale re-run is not blocked.** Re-running an old workflow run redeploys that run's commit. A guard (refuse
  a commit that is not newer than what is serving) would need the currently serving commit and an ancestry check,
  and a docs-only commit to main after the run must not make it refuse; it was left out as more machinery than an
  internal tool needs, and the summary prints the right rollback command instead.
- **Dependabot is weekly and grouped, with majors reviewed by a person.** Six update blocks, one pull request per
  block a week, so updates arrive as a short list and the open-PR limit (2 or 3) stops a backlog. npm and uv group
  only minor and patch releases, so a **major** is always its own pull request. TypeScript's major and minor are
  ignored (the `~5.9` pin, `frontend/AGENTS.md`, Gotchas). Python and Node base images are **not** ignored: a new runtime version
  should arrive as a pull request that CI (including the Cloud Run `image` job) runs against, and a person
  decides. Labels are left to Dependabot's defaults, because a label that does not exist in the repository makes
  it skip the pull request's labels with a warning. The schedule is Singapore time, as the application's
  (`TIME_ZONE`).
- **One operations guide, beside what it operates.** `deploy/gcp/README.md` is the single place for running the
  Google Cloud deployment, linked from the README (it used to be linked from the Compose guide too), and it refers to the module README
  (`deploy/gcp/terraform/README.md`) for inputs, outputs and the IAM table instead of repeating them. It repeats
  only what a person needs while acting (the repository variables, the connection formula, the commands). It says
  how far each command was checked (flags against `gcloud --help`, behaviour in Docker, nothing against
  Google) so that nobody mistakes it for a tested runbook.
- **One-off commands go through the existing jobs, not a third "management" job.** The worker job's command is
  `python`, so replacing its arguments is enough, and a new job would need its own IAM and its own image updates
  from the pipeline. The cost is that anyone who may execute a job with other arguments may run any Django code
  against production; the guide says to treat that as database access. The Scheduler account cannot do it (it holds
  `run.invoker`, which starts a job but cannot override its arguments).
- **Break-glass is jobs first, the Django admin last, and the admin has a Terraform switch.** Almost every lockout
  is fixed by a job (reactivate a person, clear `microsoft_oid`, a new `initial_admin_email` and the `migrate`
  job), which needs no password and exposes nothing. The password route remains for when people must keep working
  while Microsoft is broken. `ENABLE_ADMIN` was fixed at `false` in Terraform, which left only `gcloud ...
  --update-env-vars`, a change Terraform silently reverts and the pipeline must not make; `enable_django_admin`
  puts it where every other setting is, rolled out by a deploy and visible in a plan. The temporary
  administrator's password is passed to one job execution, which records it, so the guide asks for a one-time
  password and deactivation afterwards rather than building secret plumbing for a rare step.
- **Restores use Google's commands and keep the instance's name.** There are no scripts to maintain: a backup
  restore overwrites the instance (`NAME-db`, or `database_instance_name`) in place (the application and
  Terraform keep pointing at it), and a point-in-time restore is always a new instance, which is brought back by
  backing the clone up and restoring that backup onto the live instance (not tried), not by repointing the
  application, which would make Terraform and the running service disagree about the database.
- **The first deployment takes two applies.** The real Microsoft secret goes in before the placeholder is removed,
  and `initial_admin_email` is set before the first deploy, so the Microsoft settings, the placeholder switch and
  the first administrator all land in the second apply.
- **The Cloud SQL instance can be named apart from everything else** (`database_instance_name`, null by default,
  which keeps `NAME-db`). A deployment may want the service and its accounts called
  `example-app` and the database instance `example-db`; deriving every name from one base had made that
  impossible without renaming the service. A new, optional variable was the smaller change than a second naming
  scheme, and it leaves every default, test and document that says `NAME-db` true. The instance name is part of
  the connection name the application is given, so it is chosen once: changing it later replaces the instance
  (the validation allows Cloud SQL's own rule, 2 to 98 lower-case letters, digits and hyphens). The PostgreSQL
  database inside it stays `database_name` (`logistics`) because a database name cannot hold a hyphen.
- **The notifications bell is built from the dashboard summary, not a notification store.** The layout asked
  for a bell in the header, and nothing on the server records notifications (email is the channel, through
  the outbox). The dashboard endpoint already returns what needs someone now, scoped to what they may see, so
  the bell lists that and adds no model, migration or endpoint. What is "new" is kept per person in the
  browser's `localStorage`, so it does not follow someone to another device; a server-side store with a read
  state would be the next step if people need that, or need things the dashboard does not hold (a comment, a
  change by someone else).

## The Telegram bot (16 Dec 2026)

The owner asked for a Telegram bot, with linking and Telegram reminders, hosted on Telegram's serverless platform, and asked to be consulted on the design. What they chose is in the root `AGENTS.md`, section 2; the reasons and the choices made while building are here.

*Since 17 Dec 2026 there is a second way to host the bot, which makes two statements below untrue of it: that the web service never holds the bot token, and that the Bot API client only sends notifications. They remain true of the Serverless way described here. See "The Telegram bot's second host", after this section.*

**Chosen by the owner**

- **Telegram Serverless, as a thin relay.** The owner pointed at https://core.telegram.org/bots/serverless: Telegram runs the bot's own JavaScript (a V8 sandbox with the `sdk`, no npm packages, its own SQLite, `kv`, tasks, outbound `fetch`) and manages the webhook. The bot is a relay (`telegram-bot/`, about a hundred lines) and **all the logic stayed in Django**, which already has the services, permissions, audit, emails and tests; the alternative (logic in the sandbox, state in its SQLite, a few endpoints on the site) would have duplicated every rule in a language this repository cannot test against the real platform. The price is one new trust point, the gateway secret (below).
- **Notifications are pushed by the site's worker** with the Bot API and the bot token (the same outbox, retries, dedupe keys and on-demand start as email), not pulled by a Telegram schedule: seconds instead of up to a minute, and a task that runs at most once with no retry would have needed its own claim-and-acknowledge protocol. The token is in Secret Manager for the worker's service account only (like the SMTP password); the web service never holds it (**except in webhook mode, 17 Dec 2026, below**).
- **The bot's code is deployed by GitHub Actions** (`deploy-bot.yml`, a `TGCLOUD_TOKEN` secret in a `telegram-bot` environment), which the owner chose over an operator running `npx tgcloud push`. It is the first credential the pipeline holds (the Cloud Run deploy uses none): the token can replace the bot's code and read what it stores, so the environment can carry required reviewers, and the secret is given to the one step that runs the CLI and nothing else.
- **A Telegram copy of everything email sends**, with a per-category Email/Telegram choice, **as a summary** (reference, committee, items, dates, counts, a View button; never a contact's details or the purpose and remarks people typed; notes cut to 250 characters). Telegram bot chats sit on Telegram's servers and are not end-to-end encrypted. The whitelist (`notify.SAFE_LABELS`) is closed: a new row label stays out of Telegram until someone adds it.
- **Read only first, Read and act as a choice** (the same two choices an access key has), plus a confirmation tap on **every** change, bound to the chat, single-use, ten minutes. The bot's staff steps and the Approve/Reject buttons on alerts are reachable only with Read and act.
- **Linking**: a code in both directions and "Log in with Telegram". "Both directions" is what was offered and chosen: a code started on the site (a `t.me` link, the bot sends the code, the person types it on the site) and a code started in Telegram (`/link`, the bot gives the code, the person types it on the site). **One variant was not built**: the site showing a code that the person sends to the bot. If that is what "OTP sent by the site" meant, it is a small addition that reuses `LinkChallenge`. A typed handle that differs from the linked account's username is **the person's choice** (take Telegram's, or keep theirs unverified); a blank one is filled. Verification is *derived* (the handle equals the linked username), not stored, so editing the handle simply makes it unverified.
- **Unlinked people get a few words** (three in ten minutes, then silence) rather than nothing, and the handshake; groups are ignored.

**Made while building**

- **The numeric Telegram id is the identity**; the username is a cache that follows renames. One account per person and per Telegram account, both unique in the database.
- **Codes are eight digits and keyed-HMAC digests** (a bare hash of six or eight digits could be reversed from a leaked row), ten minutes, single-use, five wrong guesses per site challenge and ten tries per fifteen minutes per person across challenges, because a code that came from `/link` is looked up by value. The site **shows which Telegram account** a code belongs to and asks the person to confirm before linking, so someone talked into reading out a code does not link a stranger's account; the chat is told who it was linked to, with `/unlink`.
- **Refusals are answered, not raised**, and the services raise only after their own commit: the project's exception handler rolls the request back, which would have undone the count of wrong guesses and the rate-limit charge. (Found in the first draft, by a test that runs with real transactions.)
- **The bot runs the MCP tools** through `TelegramPrincipal` rather than calling the services itself, so permissions, committee scoping, validation, audit, emails and the "no tool for people, roles, settings, keys or the audit log" boundary are the ones the assistants have, and a change to a tool changes both. The audit label is `Telegram: <id>`, which the audit page already splits into "via Telegram".
- **The gateway secret is a bearer secret in the bot's `kv`**, because the Serverless documentation names no secret store and no signature on what the sandbox relays. Consequence, stated plainly: **whoever holds the secret can act as any linked Telegram account at its chosen access.** Mitigated by read only being the default, the per-account rate limit, an audit entry on every change, a notice in the chat when access changes, one-step rotation (a second secret is accepted meanwhile) and the kill switch (`TELEGRAM_ENABLED`). The relay also refuses any action the site returns for another chat or another method than four, so a compromised site cannot make the bot do more than reply in the chat that wrote. Whether the sandbox has `crypto.subtle` (to sign each request) is unknown; if it does, signing is the next step.
- **A secret that holds Terraform's public placeholder is read as not set**, never as a credential: otherwise the placeholder that lets a Cloud Run revision start would have been a known gateway secret.
- **Telegram login is OpenID Connect, not the old widget**, because the new flow is a standard code-plus-PKCE flow the server runs itself (the legacy widget verifies a hash made with the bot token, which would have put the token in the web service). The account is the numeric `id` claim; the `telegram:bot_access` scope lets the bot write first. It is stubbed from the documentation and has not run against Telegram.
- **The bot's code reaches Telegram by `fetch`, `push`, `webhook` in CI** (not a bare `push`): the CLI refuses a plain push to a bot that already has code when the project has never synced, and a CI checkout never has. So the repository is the source of truth and a module edited in @BotFather is overwritten at the next deploy.
- **A refused bot token is a setup problem, not the message's fault** (`401` and `404` keep a message waiting without spending an attempt and log an ERROR; every other `4xx` is final), so an operator who revokes and replaces the token loses nothing, however long it takes.
- **No Telegram SDK and no new service**: the Bot API is called with `requests` for `sendMessage` only (webhook mode, below, adds the replies and the operator's command), and the log filter and the error handling make sure the URL (which holds the token) never leaves `botapi.py`.

## The Telegram bot's second host: a webhook to the site (17 Dec 2026)

The owner asked for an alternative to Telegram Serverless. Two were on offer: **a webhook from Telegram straight to the site**, and **long polling** (`getUpdates`) in the worker. The owner chose the webhook. What was chosen is in the root `AGENTS.md`, section 2; the reasons, the price and the choices made while building are here. The design is `backend/apps/telegram/AGENTS.md`, "Webhook mode"; the operator's guide is `deploy/gcp/README.md`, section 17; what was and was not run is in `docs/verification.md`.

**Chosen by the owner**

- **A webhook to the site, not long polling.** Telegram posts every update to `POST /api/telegram/webhook`; the site checks Telegram's own secret-token header, handles the update with the code the gateway uses, and **sends the replies itself** through the Bot API. The reasons: there is **no relay and no third-party sandbox** in the path (the Serverless runtime's limits were the least-verified part of the 16 Dec design); **nothing to deploy to Telegram** (no `tgcloud`, no `TGCLOUD_TOKEN` credential in GitHub, no second deployment target); it **scales to zero on Cloud Run** like the rest of the site, because a post wakes it and no process has to stay up; and the secret is **Telegram's own `secret_token` header**, kept in Secret Manager, not a bearer secret that a relay holds in storage nobody has documented.
- **Opt-in and off by default.** One Terraform variable, `telegram_webhook_enabled` (default `false`, which needs `telegram_enabled`), decides whether the web service is given the webhook secrets and the bot token; until it is turned on and `telegram_webhook set` has been run, nothing changes. Serverless stays, and is not deprecated: the two are **alternatives** (a bot has one webhook; `telegram_webhook set` replaces the one Telegram Serverless manages, and `npx tgcloud webhook sync` puts it back).

**What it costs, and what it changes about the 16 Dec design** (accepted by the owner)

- **The web service holds the bot token in this mode.** On 16 Dec the design said the token lived in the worker only and the web service never held it, which meant the one workload the internet reaches could not send as the bot or re-point its webhook. Now it is **the worker always, the web service only in webhook mode.** Someone who gets a way into the web service gets the token (and the webhook secret). The Serverless way keeps the old posture exactly.
- **The contract tests name three legitimate callers of the Bot API client, not one**: `outbox.py` (the worker's notifications), `replies.py` (the web service's replies, webhook mode only) and the `telegram_webhook` command (the operator's side). Everything else stays tied down in `test_deploy_contract.py`: the token is read in `botapi.py` alone, the webhook secret in `webhook.py` alone, `replies.py` is reached from `webhook.py` alone, the worker's code imports none of the web-side modules, and Terraform gives each workload only what it reads, in **both** cases of the switch.
- **What it does not worsen: a stolen webhook secret is blind.** The webhook always answers `{}` and the replies go through the Bot API to the chat the update names, which is the real person's. Someone forging updates with the secret can cause what that person's access allows (audited, rate limited) but reads nothing back, and the person sees the bot speak. With the gateway secret the answer carries the replies to the caller.

**Made while building**

- **One pipeline, two doors.** The webhook calls the gateway's own functions (`read_body`, `parse_update`, `handle_update`, `secret_matches`, in `gateway.py`, not a new module, so the earlier tests' patches of it still hold). The two endpoints cannot read, limit, de-duplicate or handle an update differently, and share one record of handled `update_id`s. They differ in who is talking and who answers.
- **Replies run after the commit, once, in the request.** After, so a reply is never sent for work that was rolled back and a slow Bot API holds no database transaction; at most once, because the update is already recorded and a retry would repeat a message; in the request, so that nothing outlives it (no queue, no thread). The cost is that one request can wait up to five Bot API calls of ten seconds each, and whether Telegram's delivery timeout allows that has not been tried.
- **The relay's whitelist is ported** (`replies.validate`), applied to what the site's own handlers produced, so that a bug in the site still cannot make the bot do more than reply in the chat that wrote: three methods, each one's own parameters, only the site's own address in a link button, this update's chat and this update's button press, at most five actions. A refusal is logged as a bug in the site. One difference: `callback_data` is held to 64 **bytes**, Telegram's rule. The two copies of the rule (`relay.js` and `replies.py`) are kept equal by hand.
- **Failures are `200` with a notice, so Telegram never retries a poisoned update.** A non-2xx makes Telegram send the same update again, and it delivers in order, so an update that always fails would hold up every update behind it. A malformed update, a rate limit, a repeat and a bug in the handler are all `200 {}`; the log says which. A person who wrote a message that failed is told so once a minute per chat; a person who pressed a button is not (pressing again costs nothing). The deliberate non-2xx are `405`, `401`, `503`, `411` and `413`.
- **`503` before anything is consumed when the token or the secret is missing.** A setup problem that retrying may cure must not cost updates: the check comes before the body is read and before any record, so Telegram's retry is handled once the operator has fixed it. While it is broken Telegram queues and retries for a limited time (how long, and what it does to the order, has not been observed here, and the operator's guide names no figure).
- **A switched-off bot still says so** (once a minute per chat, `200`), as the relay does on a `404`, so a person is not left thinking it is broken. There is no `404` for `TELEGRAM_ENABLED` false, and the check comes after the secret, so only a holder of the secret learns anything.
- **The command is on the operator's side, not a Cloud Run job.** `telegram_webhook set | info | delete` needs the webhook secret, and a job execution records its arguments and variables, so running it as a job would put the secret on record and mean a job holds it. It runs from the operator's machine or a one-off container with the values in the environment, and a contract test refuses any Terraform file that runs it as a job. It asks `webhook.current_secret()` for the value so that `webhook.py` stays the setting's one reader.
- **`max_connections` is 4** (Telegram's default is 40, its range 1 to 100). Each delivery in flight holds a database connection and may make Bot API calls, so a small default keeps a burst from using up the connection budget; `--max-connections` changes it. 4 is a guess for a bot this small, not a measured number.
- **The webhook secret is held to Telegram's own rule at start-up**: 1 to 256 characters of `A-Za-z0-9_-`, and 32 at least for us. A value Telegram would refuse (base64 with `=` or `+`, say) stops the application starting instead of making `telegram_webhook set` fail on the day it is used. The gateway's secrets keep their older rule.
- **Both secret containers exist in both modes**, with the usual placeholder versions, so choosing the webhook later is a `terraform.tfvars` change and a secret value, not a resource that did not exist. The switch only chooses the web service's secret list, and the environment and the access grants follow that one list so they cannot disagree.
- **Leaving a mode clears its secrets.** Going to the webhook for good, the operator puts a placeholder over the gateway secret (and its previous value) so the gateway answers `503`; going back to Serverless, over the webhook secrets, so a leaked old value stops mattering.

**The road not taken: long polling in the worker.** The worker would call `getUpdates` itself: no public endpoint, no webhook secret, the token in the worker alone and nothing new on the web service, which is the better posture of the three. It was not chosen because it needs a process that is always running, and this deployment has none (the web service scales to zero and the worker is a short job started on demand and by a scheduler).

## The interface revamp (22 Dec 2026)

The owner asked for the interface to be reviewed and revamped for usability and looks, with animation where it fits. The choices below were made while doing it. The review used Apple's Human Interface Guidelines as a source of principles for a web app; their text was not to hand, so none is quoted or checked. The NTUSU brand (colours, Garet and Poppins, logos) is unchanged.

- **Type follows the browser.** The root size was a fixed `14px`, which ignored a person's text-size setting and made the smallest labels `10.5px`. It is now `87.5%` (the same 14px at the default), with nothing below 12px. Labels, table headings and notices are sentence case; upper case is kept for page and section titles, as the brand's "Title" style has it.
- **Phones get their own layout, not a squeezed one.** A bottom tab bar replaced the drawer (the sections are one tap away and visible), with administration behind **More**. Lists are rows: a table there hid the due date, the status and how many were available off the side. Dialogs are sheets from the bottom edge.
- **Motion only where something opens, moves or changes** (dialogs, menus, toasts, the tab marker, a record's rail and the stock bar), short, and gone for a person who asks for reduced motion. No page-load sequence and no hover lifts.
- **A record's rail claims only what the server records.** A cancelled loan or storage request shows no approval step, because the stored decision time may be the approval's or the cancellation's.
- **The dashboard's "Needs attention" list is the bell's list** without low stock, so the two cannot disagree. The counts became one loan flow (waiting, to hand over, out) instead of nine cards of equal weight.
- **The stock bar uses four new colour tokens**, not the status tones: they sit side by side as fills, so they were checked against each other for colour-vision deficiency, and every part is also listed by name and number.
- **Buttons may wrap their label.** With text following the browser setting, a one-line button could be wider than a phone.

