# LogisticsTracker

The internal store-room logistics tracker for the NTU Students' Union Operations Support Committee
(OSC). It replaces the "Store Room Logistics Tracker" spreadsheet with a web app:

- **Inventory**: equipment the union owns, with how many are out on loan, damaged, in the room and
  available to borrow (derived, never typed).
- **Loans**: committees request equipment, OSC approves, hands it over and records returns (including
  partial returns and damaged items).
- **Storage**: what other committees keep in the store room, with put-in and take-out requests and
  reminders before the expected removal date.
- **People**: Microsoft sign-in (invite-only), configurable roles, committee scoping, an audit log,
  and email notifications that every user can switch on and off.

React single-page app + Django REST API + PostgreSQL, all run from Docker.

## Try it

You need Docker with Compose. Nothing else.

```sh
docker compose up --build
```

| URL | What |
|---|---|
| http://localhost:5173 | The app. Choose **admin** under *Development sign-in*. |
| http://localhost:8025 | Mailpit, which catches every email the system sends |
| http://localhost:8000/api/schema/ | The API's OpenAPI schema |

The first start applies migrations and loads the default roles, committees, locations and return
conditions. Source is bind-mounted, so edits to the backend and frontend reload automatically.

To start again from an empty database (and no photos): `docker compose down -v`.

## Deploy it

`compose.prod.yaml` runs the production stack (Caddy, API, worker, PostgreSQL). See
[`deploy/README.md`](deploy/README.md) for TLS, the Microsoft Entra setup, backups and upgrades.

## Working on it

[`AGENTS.md`](AGENTS.md) is the guide for contributors and AI coding agents: architecture, commands,
conventions, the commit rules and the gotchas. Read it before changing anything.

```
backend/    Django project (REST API, background worker)
frontend/   React SPA
deploy/     Caddyfile, backup and restore scripts, deployment guide
docs/       the original spreadsheet, kept for reference
```
