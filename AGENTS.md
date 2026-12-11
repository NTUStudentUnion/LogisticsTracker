# AGENTS.md

Guidance for AI coding agents (and humans) working on **LogisticsTracker**, the internal
store-room logistics tracker for the NTU Students' Union (NTUSU) Operations Committee.

> Keep this file current. If you change architecture, commands, conventions or the data model,
> update the relevant section in the same commit.

## 1. What this system does

It replaces the spreadsheet `docs/reference/Internal_Tracking_System.xlsx` (the "Store Room
Logistics Tracker"). The spreadsheet has four working tabs, which map to app modules:

| Spreadsheet tab | App module | Notes |
|---|---|---|
| Inventory (left, "our equipment") | `inventory` | Owned qty, damaged qty, location. `On loan` and `In room` are **derived**, never typed. |
| Inventory (right, "stored by other committees") | `storage` | Derived from the storage ledger. |
| Loan Log | `loans` | One loan has many lines. The sheet's three fixed "return slots" become unlimited return records. |
| Storage Log | `storage` | Ledger of `Put in` / `Took out` entries per committee. |
| Lists | `catalog` | Committees, locations, conditions: editable in the UI. |

Beyond the spreadsheet, the system adds: Microsoft sign-in, invite-only users, configurable roles
with committee scoping, a self-service request and approval workflow, email notifications with
per-user preferences, and an audit log.

## 2. Product decisions (already agreed with the owner, do not re-litigate)

- **Workflow**: self-service requests with OSC approval. Committee members request loans and
  storage changes; OSC (Operations Committee) staff approve, issue, record returns.
- **Sign-in**: Microsoft Entra ID (OAuth 2.0 authorization code flow). **Invite-only**: an admin
  pre-registers a user's email and role; anyone else who authenticates is rejected.
- **Roles**: configurable. Roles are sets of permission codes chosen from a fixed registry in code.
  Users are also tied to one or more committees; "view all" permissions lift the committee scope.
- **Email**: loan lifecycle, due-soon/overdue reminders, storage confirmations and removal
  reminders, OSC alerts and weekly digest. Every user can opt in or out per event type in their
  settings. Sending goes through Microsoft Graph (`sendMail`) with an SMTP fallback; console/Mailpit in dev.
- **Design**: the NTUSU brand system (https://claude.ai/artifact/Q2sfb6jdRiz8etantp7dVF).
  Formal pairing 2: Garet (headings) + Poppins (body). Primary blue `#171B60`, primary red `#86090F`.
  British English, dates like `3 Nov 2020`, times like `08:30am`. See section 8.
- **Language**: British English in UI copy, code comments and docs.

## 3. Tech stack

| Layer | Choice |
|---|---|
| Backend | Python, Django, Django REST Framework, drf-spectacular (OpenAPI), PostgreSQL |
| Auth | Server-side Microsoft OAuth (`msal`), Django session cookie, same-origin SPA (no tokens in the browser) |
| Background work | PostgreSQL-backed email outbox plus a single `worker` process (no Redis, no Celery) |
| Frontend | React, TypeScript, Vite, React Router, TanStack Query, Tailwind CSS (NTUSU tokens), Radix UI primitives |
| Package managers | `uv` (backend, `uv.lock`), **Yarn classic 1.x** (frontend, `yarn.lock`) |
| Packaging | Docker everywhere: dev and production Compose stacks, multi-stage Dockerfiles |

## 4. Repository layout

```
AGENTS.md              this file
README.md              short human intro and quick start
compose.yaml           DEV stack (hot reload, Mailpit, bind mounts)
compose.prod.yaml      PRODUCTION stack (built images, Caddy, restart policies)
.env.example           every environment variable, documented
backend/               Django project (see backend/README or section 6)
frontend/              React SPA
deploy/                Caddyfile, backup scripts, deployment notes
docs/reference/        the original spreadsheet, kept for reference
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
`storage`, `notifications`, `audit`, `api`, `frontend`, `backend`, `docker`, `deps`, `docs`.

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
