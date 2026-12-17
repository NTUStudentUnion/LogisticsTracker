# Backend (`backend/`)

Guidance for working on the Django backend: how it is laid out and the conventions every app follows. The root `AGENTS.md` holds the product decisions and the commands. Some apps have a file of their own beside their code, because their rules are long; read it before you work in that app: `apps/accounts` (access keys and OAuth), `apps/mcp` (the assistant endpoint and its tools), `apps/notifications` (email and the worker), `apps/telegram` (the Telegram bot: linking, the gateway, webhook mode, notifications on Telegram), `apps/core` (serving the SPA, the database settings, the repository-wide tests) and `apps/inventory` (equipment photos).

## Backend architecture

Django project in `backend/`; settings in `config/settings.py` (all deployment values come from the
environment; see `.env.example`). Apps live in `backend/apps/`:

| App | Owns |
|---|---|
| `accounts` | `User`, `Role`, `AccessToken`, the permission registry, Microsoft sign-in, invitations, users/roles API, personal access tokens, and OAuth (`OAuthClient`, `OAuthConnection`, `OAuthCode`: the rules in `oauth.py`, the consent screen's API in `oauth_api.py`) |
| `catalog` | `Committee`, `Location`, `Condition` (the editable lists) |
| `inventory` | `Item` (equipment the union owns), `ItemImage` (its photos), image processing and storage |
| `loans` | `Loan`, `LoanLine`, `LoanReturn`, the request / approval / return workflow, reminders |
| `storage` | `StorageEntry` ledger, stored-items view, request workflow, removal reminders |
| `notifications` | email outbox, preferences, transports, the worker and its job registry, and `trigger.py`, which starts the worker job when mail is queued (Cloud Run) |
| `dashboard` | the dashboard summary and the weekly OSC digest |
| `audit` | `AuditEntry`, `audit.record(...)` and `audit.via(...)` (tags entries made on someone's behalf) |
| `mcp` | The Model Context Protocol endpoint at `/api/mcp`: the HTTP view (kill switch, `Origin`, key, rate limit, body bounds), JSON-RPC and protocol envelope, tool registry, tools; and the OAuth protocol views an assistant calls (`oauth_views.py`: discovery documents, registration, token, revocation); one small model, `RateCounter`, which holds the request-limit counts |
| `telegram` | The Telegram bot's side of the site: linked accounts and the ways to link (a code in either direction, Telegram login), the gateway the Serverless bot relays to (`/api/telegram/gateway`) and the webhook Telegram can post to instead (`/api/telegram/webhook`, which makes the site send the replies), what the bot does for a linked person (through the MCP tools, as them, with a confirmation tap for every change), the Telegram outbox and the mirror of every email notification. See `apps/telegram/AGENTS.md` |
| `core` | `SiteSettings`, base viewsets, exceptions, pagination, `seed_defaults`, `spa.py`, which serves the built SPA when `SPA_DIST_DIR` is set (Cloud Run), and `middleware.py` (the health check answers whatever `Host` a probe sends) |

### Layering

`models` hold data and invariants; **`services.py` holds the business rules** and raises
`DomainError` / `Conflict` (from `apps.core.exceptions`); `api.py` is thin (serializers, viewsets,
`permission_map`); `emails.py` builds the emails for events; `jobs.py` registers scheduled work.
Put rules in services so the API, the worker and tests all share them.

### Conventions to follow

- **Permissions.** Every viewset declares `permission_map`: an action name or lower-case HTTP method
  mapped to a permission code, a tuple of codes (any of), or `()` for "any signed-in user". **A
  missing entry is denied** (403), so an unmapped verb can never leak. Roles with `grants_all` hold
  every code. Add a permission to `apps/accounts/permissions.py` first.
- **You may only hand out what you hold.** `users.manage` and `roles.manage` must never be a way to get
  more access than you have. The rule is in `apps/accounts/services.py` (`ensure_can_give_role`,
  `ensure_can_manage_user`, `ensure_can_give_permissions`, `ensure_can_edit_role`) and the users and roles
  serializers call it; a refusal is a `403` `DomainError` with a message that says what to do. Nobody may change
  their own role (an Admin included). Unless the actor's role grants everything (`grants_all`), they may give a
  person a role, or put a permission into a role, only if the actor holds it (a narrower permission counts as
  held when a wider one is: `permissions.IMPLIES`, so a manager with `loans.view_all` may hand out
  `loans.view`), and may not edit, deactivate, reactivate, re-address or delete a user, or edit a role, whose
  *current* role holds anything they do not (otherwise a manager could re-address a pending Admin invitation to
  a mailbox of their own, or lock the administrators out). The last-active-administrator check remains behind
  it. A new endpoint that assigns roles or permissions must call the same functions;
  `apps/accounts/tests/test_privilege_escalation.py` holds the cases.
- **Committee scoping.** `scope_to_committees(user, queryset, view_all=(...))` limits rows to the
  user's committees unless they hold a `*.view_all` (or `*.manage`) permission.
- **Transactions.** `ATOMIC_REQUESTS` is on and the exception handler marks the transaction for
  rollback, so a rejected request never leaves partial writes. Lock the parent row before the
  child rows (loan, then items; the storage committee row) to avoid deadlocks.
- **Errors.** Domain errors are `{"detail": "...", "code": "..."}` (400, or 409 for `Conflict`);
  validation errors are DRF's field-keyed body. `detail` is safe to show to users.
- **Audit.** Record meaningful changes with `audit.record(actor, action, entity, summary, changes)`.
  `AuditedModelViewSet` does it for plain CRUD. Work done for someone, such as an AI assistant
  acting through a personal access token, runs inside `with audit.via("MCP: <key name> (<prefix>)"):`; every
  entry written inside, by any service, gets that label in `AuditEntry.via`. The label lives in a
  `ContextVar` (per thread, restored on exit even after an error), so services never need to know
  about it and one request can never tag another's entries.
- **Derived, never typed.** Inventory `on_loan`, `reserved`, `in_room` and `available` are computed
  in the database (`apps/loans/stock.py::with_stock`): `in_room = owned - on_loan - damaged`,
  `available = in_room - reserved`. Stored quantities are computed from the completed storage
  ledger by (committee, location, lower-cased name), with `canonical_name` keeping spelling stable.
  Never add columns for these.
- **Ordering.** Django ignores `Meta.ordering` on grouped/annotated queries; order explicitly.
- **Migrations must be safe for the previous release (expand, then contract).** The Cloud Run pipeline runs
  the `migrate` job *while the previous revision is still serving*, and rolling traffic back puts the old code
  on the new schema, so every migration has to work under the code that is live when it is applied. Make
  schema changes in two releases: **expand** first (add a table, add a column, add an index), and only
  **contract** (remove or rename something) in a later release, once no code that still uses the old shape
  can be running. In practice:
  - A new column that is `NOT NULL` needs `db_default=` (or `null=True`). **A Python `default=` is not
    enough**: Django fills the existing rows and then drops the default from the column, so the old code's
    `INSERT`, which does not know the column, fails. (Checked against PostgreSQL: `default=` alone fails with
    a not-null violation; `db_default=` and `null=True` do not.) This is what `audit` 0002 (`via`) and
    `accounts` 0002 (`theme`) did; nothing was deployed then, so it is history, and
    `deploy/gcp/README.md` ("Migrations and the previous revision") records it.
  - Never remove or rename a column, table or model in the same release that stops using it. Release N stops
    reading and writing it (a nullable column is left behind); release N+1 drops it.
  - Changing a column's type or length, making an existing column `NOT NULL`, or adding a unique or check
    constraint can break the old code's writes: make the old code comply in an earlier release first.
  - A data migration (`RunPython`, `RunSQL`) runs while the old code is writing: keep it idempotent and short,
    and do not rewrite a big table in one statement.
  - `apps/core/tests/test_migration_safety.py` enforces the common cases (no database needed). It refuses
    any migration that has `RemoveField`, `DeleteModel`, `RenameField`, `RenameModel`, `AlterModelTable`,
    `AlterField`, `AddConstraint`, `AlterUniqueTogether`, `RunPython`, `RunSQL`, `SeparateDatabaseAndState`
    or any other operation it does not know, or an `AddField` that is `NOT NULL` without `db_default`. When
    one of those is really safe, put a comment line in the migration: `# deploy-safe: <why the previous
    release keeps working, at least 15 characters>`. The twelve migrations that existed when the rule was
    introduced are listed in the test (`GRANDFATHERED`); **never add a name to that list**.
- **British English** in user-facing text, comments and docs. Dates as `3 Nov 2020`, times `08:30am`.

## Data model

| Model | Key fields and rules |
|---|---|
| `Role` | `name`, `permissions` (list of codes), `grants_all`, `is_system`. System roles cannot be renamed or deleted. |
| `User` | email (unique, case-insensitive), `role`, `committees`, `microsoft_oid` (null until first sign-in, which is what "invitation pending" means), `is_active`, `display_name` and `display_name_confirmed` (an invitation may leave the name out: `apps/accounts/names.py` guesses one from the email, without the `#` NTU addresses and names carry, and marks it unconfirmed; at sign-in an unconfirmed name is replaced by Microsoft's `name` claim, cleaned the same way; the SPA then asks the person to keep or change it, and saving `display_name` through `/api/v1/me/` confirms it. An administrator typing or changing a name confirms it; clearing it guesses again and hands the choice back), `theme` (`system` default, `light` or `dark`: the person's colour scheme, saved on the account so it follows them between devices; the user edits it through `/api/v1/me/`, administrators cannot, and it is not audited), `phone` (free text, at most 40) and `telegram` (the handle written with its `@`, `@example`: 5 to 32 letters, digits or underscores, starting with a letter, never ending in an underscore or holding two in a row; blank means not given; the rule is `apps/accounts/contacts.py` and the SPA's `lib/telegram.ts` repeats it; not unique), and `profile_completed` (false for everyone invited from now on; the SPA shows the welcome step, which asks for the name, phone and Telegram, before anything else until `PATCH /api/v1/me/` sends `profile_completed: true`, which is never undone. Phone and Telegram may be left blank there: the step is asked once, not demanded. Migration `0007` starts the column true, so nobody who already signs in is asked, except an invitation nobody has used yet). No passwords except the break-glass superuser. |
| `AccessToken` | A person's personal access token for an AI assistant: `user` (cascade), `name` (at most 60), `token_hash` (SHA-256 hex, unique; the token itself is never stored), `prefix` (eight non-secret characters for display), `scope` (`read` or `read_write`), `expires_at` (required, 30/90/365 days out), `created_at`, `last_used_at` (touched at most once a minute), `revoked_at` (soft revoke; rows are kept). Its status is derived: revoked, else expired, else active. Created and revoked only through `apps.accounts.services`. `connection` (nullable FK to `OAuthConnection`) is set for the short-lived access tokens that OAuth hands out; those are neither counted in the ten-key cap nor listed with the person's keys. See `backend/apps/accounts/AGENTS.md`. |
| `OAuthClient` | An assistant that registered itself (RFC 7591): `client_id` (unique), `name` (a name the client gave: it proves nothing and is shown as text), `redirect_uris` (JSON list, at most five), `created_at` (there is no "last used" field: whether a client was ever approved is read from its connections). Public clients only (no secret). One nobody ever approved (no connection, no authorisation code in flight) is removed after 12 hours, or earlier, oldest first, when the 5000 limit is reached; a client a person has connected is never removed to make room. |
| `OAuthConnection` | One person's consent for one assistant: `user`, `client`, `scope` (`read` or `read_write`, **the person's choice**), `prefix` (eight non-secret characters that name it in the audit log), `refresh_hash`, `previous_refresh_hash`, `alternate_refresh_hash` (SHA-256; the previous one is how reuse of a copied refresh token is spotted; the alternate is a second good token that exists only after a retry) and `refresh_rotated_at` (when the previous one was replaced: a retry within 60 seconds of it is not a copy), `created_at`, `expires_at` (90 days after approval), `revoked_at`. Status is derived as for keys. Created and ended only through `apps.accounts.oauth`. |
| `OAuthCode` | A single-use authorisation code: its hash, the connection it will become, the PKCE challenge, the redirect address it was issued for and `expires_at` (two minutes). Burned the first time it is presented. |
| `Committee` / `Location` / `Condition` | Named, `is_active`; never deleted (history refers to them). `Condition.stock_effect` is `none`, `damaged` or `lost`. A `Committee`'s `name` is its short name as used on the floor (`OSC`, unique ignoring capitals, and what lists, emails and the audit log show); `full_name` (optional, at most 120 characters, unique ignoring capitals when set) is the name in full (`Operations Support Committee`) and is what a picker leads with, falling back to `name` when blank; `division` is one of the union's five divisions (`policy`, `finance`, `student_activities`, `communications`, `secretariat`, the `Division` choices in `apps/catalog/models.py`) or blank for the union as a whole, and is the category a picker groups by. See `docs/decisions.md`, "Committees have a full name and a division". |
| `Item` | `owner` (committee), `location`, `owned_qty`, `damaged_qty`, `is_active`. Edits that contradict current loans are refused. Has up to 8 `ItemImage`s. |
| `ItemImage` | One photo of an item: `item` (cascade), `token` (uuid, unique; the stored keys are derived from it), `caption` (at most 120 characters), `position` (0, 1, 2, ... without gaps; unique per item, deferred; position 0 is the cover), `width` and `height` of the full-size image, `uploaded_by`. The bytes are two WebP files in the media storage, not in the database. Created, reordered and deleted only through `apps.inventory.services`. |
| `Loan` | reference `LN-00001`, `committee`, contact, `needed_from`, `due_date`, status (`requested`, `approved`, `rejected`, `cancelled`, `on_loan`, `partly_returned`, `returned`). |
| `LoanLine` / `LoanReturn` | One loan has many lines; the spreadsheet's three fixed "return slots" became unlimited `LoanReturn` records, each with a quantity and condition. |
| `StorageEntry` | The ledger: `put_in` / `took_out`, status (`requested`, `approved`, `completed`, `rejected`, `cancelled`), `remove_by` (put-ins only; drives reminders). Only `completed` rows count toward stored quantity. |
| `SiteSettings` | Singleton: usual loan length, reminder timing, low-stock threshold, digest weekday. |
| `EmailMessage` / `NotificationPreference` / `JobRun` | The outbox, per-user category choices, and the job run bookkeeping. |
| `TelegramAccount` / `LinkChallenge` / `Pending` / `Conversation` / `SeenUpdate` | The Telegram bot (`apps/telegram`). `TelegramAccount`: one per person (`user`, one to one), the numeric `telegram_id` (unique: the identity), the cached `username` (no `@`, may be blank), `access` (`read` default, or `read_write`: the person's own choice, the same two choices an access key has), `method`, `can_message` (false once Telegram refused a message, true when they write to the bot), `last_seen_at`. `LinkChallenge`: a code being set up (`origin` site or bot, the keyed digests of the code and the `t.me` token, `expires_at` ten minutes, `attempts`, `verified_at`). `Pending`: a confirmation tied to a chat (used once, ten minutes). `Conversation`: a guided request in progress (one per chat, fifteen minutes). `SeenUpdate`: handled `update_id`s. The typed `User.telegram` handle is **verified** only while it equals the linked account's username (derived, never stored). Created and ended only through `apps.telegram.linking`. |
| `TelegramPreference` / `TelegramMessage` | A person's explicit choice to get a notification category on Telegram (no row: on; email is chosen separately by `NotificationPreference`) and the Telegram outbox (`chat_id`, `text` as Telegram HTML, `buttons`, `status`, retries; delivered by the worker like email; kept 120 days sent, 180 failed). |
| `AuditEntry` | Append-only: actor (email kept if the user is removed), action, entity, summary, field changes, `via` (at most 80 characters, blank when the person acted directly; `MCP: <key name> (<key prefix>)` when an assistant acted for them; set by `audit.via(...)`, never passed by callers; shown in the audit API and searchable with `?search=`). |

## API conventions

- Base path `/api/v1/`; sign-in endpoints under `/api/auth/`. Session cookie `logistics_session`;
  writes need the CSRF token from the `csrftoken` cookie in an `X-CSRFToken` header.
- `401` = not signed in (the SPA sends the user to sign-in). `403` = signed in but not allowed.
- Lists are paginated `{count, next, previous, results}` (25 per page, `?page=`), except the small
  catalogue lists (committees, locations, conditions), roles, the permission catalogue, an item's
  photos (at most 8) and the signed-in person's access keys, which return plain arrays. Settings is
  a single object.
  Filtering, `?search=` and `?ordering=` are available where the schema lists them.
- Workflow steps are `POST` actions, not state PATCHes: `loans/{id}/approve|reject|cancel|issue|returns`
  and `storage/entries/{id}/approve|reject|cancel|complete`. Loans and storage entries have no
  `DELETE`; cancel instead, so history stays.
- Records the user may act on carry an `actions` object of booleans; the SPA shows buttons from it.
- **Item photos** (`/api/v1/items/{item_id}/images/`): `GET` lists them as a plain array in order
  (`inventory.view`); `POST` uploads one (`inventory.manage`; **multipart**, field `file`, optional
  `caption`; the only multipart endpoint, the view picks `MultiPartParser` itself because the API
  default is JSON only); `PATCH .../{image_id}/` changes the caption only; `DELETE .../{image_id}/`
  removes it; `POST .../reorder/` takes `{"ids": [...]}`, the complete ordered list of the item's
  photo ids; `GET .../{image_id}/file/?size=thumb|full` streams the image (see `backend/apps/inventory/AGENTS.md`). Item
  payloads gain `cover` (thumbnail URL or `null`) and `image_count`; the item **detail** adds
  `images[]` (`id`, `caption`, `position`, `width`, `height`, `urls`, `created_at`). A request whose
  declared size is over about 10 MB is refused with `413` before it is read.
- The signed-in user is read from `GET /api/auth/me` (what the SPA loads on every page: identity,
  `permissions`, `committees`, `theme`, `phone`, `telegram`, `display_name_confirmed` and `profile_completed`, all read-only there) and edited through `PATCH
  /api/v1/me/`, where only `display_name`, `phone`, `telegram`, `theme` and `profile_completed` are writable. An unknown `theme` is a
  `400` keyed on `theme`; a `telegram` that is not blank and not a handle is a `400` keyed on `telegram` whose message says what to type;
  `profile_completed` accepts only `true` (a `400` otherwise). Name, phone and Telegram changes are audited as `profile.updated`; theme changes
  are not, because switching appearance is a preference, not a change to the record, and neither is finishing the welcome step.
- **Users** (`/api/v1/users/`, `users.manage`): list, create (an invitation), update, delete (an invitation nobody has used) and `POST
  .../{id}/resend-invite/`, plus **`POST /api/v1/users/bulk/`**: `{"users": [...], "send_invitations": true}`, each row what a single
  invitation takes (`email` and `role` are required; `display_name`, `phone`, `telegram`, `committees` are not; `role` and `committees` are ids), at
  most 200 rows (`MAX_BULK_USERS` in `apps/core/limits.py`). Every row is checked exactly like a single invitation, including the rule that you
  may only hand out the roles you hold, and **the rows are added together or not at all**: if any is refused the answer is a `400` whose
  `users` object names only the refused rows by position (`{"users": {"1": {"email": ["..."]}}`, the first row is `0`; a list that is
  empty or too long is `{"users": {"non_field_errors": [...]}}`) and nobody is added, emailed or audited. An address that is in the list
  twice is refused on its second row. Success is a `201` with `{"users": [...]}`, the people added, in order. Each person is audited as `user.created`, and
  emailed the same invitation unless `send_invitations` is `false`.
- **Access keys** (`/api/v1/me/tokens/`; session sign-in only, any signed-in person, their own keys):
  `GET` lists them as a plain array, newest first, including revoked and expired ones (`id`, `name`,
  `prefix`, `scope` `read` or `read_write`, `status` `active`, `expired` or `revoked`, `expires_at`,
  `created_at`, `last_used_at`, `revoked_at`; never the key or its hash). `POST` takes `name` (required,
  at most 60), `scope` (default `read`) and `expires_in_days` (30, 90 default, or 365) and answers `201`
  with the same fields plus `token`, the key itself: **the only time it is ever shown** (the response
  is `no-store`). Errors: a bad name, scope or lifetime is a `400` keyed on that field; an eleventh
  active key is a `409` `token_limit`. `DELETE .../{id}/` revokes (`204`, also when already revoked; a
  key that is not yours is a `404`). There is no `GET`, `PATCH` or `PUT` on one key. Creating and
  revoking are audited as `token.created` and `token.revoked`.
- **Connections and the consent screen** (session sign-in only, any signed-in person): `GET
  /api/v1/oauth/authorization/?client_id=...&redirect_uri=...` (the eight request fields as query parameters)
  answers what the assistant is asking for, checked: `client.name`, `redirect_label`, `on_this_computer`,
  `asked_to_act`, `replaces_existing`, `other_connections`, `max_connections`, `lasts_days`; a request that
  cannot go ahead is a `400` `{detail, code}` plus `return_url` when the assistant itself can be told.
  `POST` takes the same fields plus `decision` (`allow` or `deny`) and, to allow, `scope_choice` (`read` or
  `read_write`), and answers `{redirect_url}`. `GET /api/v1/me/connections/` lists the person's working
  connections as a plain array (`id`, `name`, `prefix`, `scope`, `status`, `created_at`, `expires_at`,
  `last_used_at`; never a token); `DELETE .../{id}/` ends one (`204`, also when already ended; someone else's
  is a `404`). Both viewsets name `SessionAuthentication401` only, so a key or an assistant's token can never
  approve, list or end a connection. Approving and ending are audited as `oauth.connected` and
  `oauth.disconnected`.
- **The OAuth protocol endpoints** (called by assistants, plain Django, **not** in the OpenAPI schema; `backend/apps/accounts/AGENTS.md`,
  "OAuth sign-in"): `GET /.well-known/oauth-protected-resource[/api/mcp]`, `GET
  /.well-known/oauth-authorization-server`, `POST /api/oauth/register` (JSON), `POST /api/oauth/token` and
  `POST /api/oauth/revoke` (form-encoded, as RFC 6749 says). Their errors are RFC 6749's `{error,
  error_description}` with `Cache-Control: no-store`, not the API's `{detail, code}`.
- **The MCP endpoint** is `POST /api/mcp` (and `/api/mcp/`, no redirect), **outside** `/api/v1/` and **not
  in the OpenAPI schema**: it is JSON-RPC 2.0, not REST. It takes only `Authorization: Bearer <key>`, never
  the session cookie or the CSRF token, and its errors are JSON-RPC bodies (see "The MCP endpoint" in
  `backend/apps/mcp/AGENTS.md` for the statuses). `/api/mcp` is the only place a key, or an assistant's OAuth token, works.
- **Telegram** (`/api/v1/me/telegram/...`; session sign-in only, any signed-in person; a key or an assistant's token is a `401`; every response is `no-store`): `GET /me/telegram/` is the status (`available`, `bot_username`, `oidc_available`, `linked`, `account` with `username`, `access`, `can_message`, `method`, `linked_at` and never the Telegram id, `handle` and `handle_state` `none`, `unverified`, `verified` or `mismatch`); `PATCH` takes `access` (`read` or `read_write`); `DELETE` unlinks (`204`, also when not linked). `POST /me/telegram/link/` starts a link with a code the bot sends (`201` `{deep_link, expires_at}`); `POST .../link/verify/` `{code}` checks a code typed on the site and says which Telegram account it belongs to (`{username, origin}`), linking nothing; `POST .../link/confirm/` links it (`201` `{handle: filled|matches|mismatch|none, status}`); `POST .../handle/` `{choice: telegram|keep}` settles a `mismatch`; `POST .../oidc/` starts Telegram login (`201` `{url}`). A refusal is `{detail, code}` (`invalid_code`, `challenge_ended`, `no_challenge`, `linked`, `telegram_taken`, `rate_limited` 429, `telegram_disabled` 409): the views answer it rather than raise it so that the count of wrong guesses is kept. `GET/PUT /me/notifications/telegram/` is the per-category Telegram choice, shaped like `/me/notifications/`. **Administrators** (`users.manage`) have `POST /users/{id}/unlink-telegram/` (`204`, `409` `not_linked`), and the users list carries read-only `telegram_linked` and `telegram_verified`. **Plain Django, not in the schema:** `GET /api/auth/telegram/callback` (the return from Telegram login; it only ever redirects to `/settings/profile?telegram=linked|mismatch|error&reason=...`), `POST /api/telegram/gateway` (the Serverless bot's endpoint; a bearer secret, never a session) and `POST /api/telegram/webhook` (the endpoint Telegram posts to in webhook mode; Telegram's secret token in the `X-Telegram-Bot-Api-Secret-Token` header, never a session; it answers `{}`, and almost always `200`, because a non-2xx makes Telegram send the update again); see `backend/apps/telegram/AGENTS.md`.
- The OpenAPI schema is the contract: `/api/schema/`. Keep it warning-free (`--fail-on-warn`).

### Permission codes

| Code | Allows |
|---|---|
| `inventory.view` / `inventory.manage` | See equipment, its photos and availability / add, edit and retire it, and upload, caption, reorder and delete its photos |
| `loans.view` / `loans.view_all` | See own committees' loans / every committee's |
| `loans.request` / `loans.manage` | Request and cancel own loans / approve, reject, hand over, record returns, record loans directly |
| `storage.view` / `storage.view_all` | As loans, for storage |
| `storage.request` / `storage.manage` | As loans, for storage requests and put-in / take-out records |
| `catalog.manage` | Edit committees, locations and return conditions |
| `users.manage` / `roles.manage` | Invite and edit users / edit roles |
| `audit.view` | Read the audit log |
| `settings.manage` | Site settings and the email outbox |
| `notifications.ops` | Be offered and sent the OSC emails |

Seeded roles (`seed_defaults`, idempotent, never overwrites edits): Admin (everything), OSC Manager,
OSC Staff, Committee Member, Viewer.

A personal access token with the `read` scope holds only the permissions flagged `read_only=True` in
the registry: `inventory.view`, `loans.view`, `loans.view_all`, `storage.view`, `storage.view_all` and
`audit.view`. A `read_write` token holds its owner's whole current role. See "Personal access tokens"
in `backend/apps/accounts/AGENTS.md`. Each MCP tool names the same code or codes as the REST action it mirrors (a catalogue test
compares them with the viewsets' `permission_map`, except that the read tools name only the read-only forms,
so a read-only key can use them all), and a tool the key may not use is not listed to it. No tool needs
`inventory.manage`, `catalog.manage`, `users.manage`, `roles.manage`, `audit.view`, `settings.manage` or
`notifications.ops`: there is no tool that edits equipment, the lists, people, roles or settings, and none
for the audit log or the outbox.

## Testing

- Backend: `pytest` + `pytest-django`, tests beside each app in `tests/`. Shared fixtures are in
  `backend/conftest.py` (`seeded`, `today`, `member`, `staff`, `make_user`, `api_client`) and each
  app's `conftest.py`. Test through the API for workflows and through services for rules. Tests that
  change behaviour ship in the same commit as the change.

## Gotchas

- **The schema depends on the database.** Django derives integer `minimum`/`maximum` in the OpenAPI
  schema from the DB backend, so generate it against PostgreSQL (not SQLite) or the contract
  check shows a false diff.
