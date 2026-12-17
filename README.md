# LogisticsTracker

The internal Logistics Tracker for the NTU Students' Union Operations Support Committee (OSC). It
replaces the old "Store Room Logistics Tracker" spreadsheet with a web app:

- **Inventory**: equipment the union owns, with how many are out on loan, damaged, in the room and
  available to borrow (derived, never typed).
- **Loans**: committees request equipment, OSC approves, hands it over and records returns (including
  partial returns and damaged items).
- **Storage**: what other committees keep in the store room, with put-in and take-out requests and
  reminders before the expected removal date.
- **People**: Microsoft sign-in (invite-only), configurable roles, committee scoping, an audit log,
  and email notifications that every user can switch on and off.
- **AI assistants**: a person can let an assistant such as Claude Code look things up and carry out
  the loan and storage steps as them, with a personal access key (see below).
- **Telegram bot**: link your Telegram account and look things up, ask for equipment (and, if you choose,
  approve and hand over) from Telegram, and get every notification there too. The bot runs on Telegram
  Serverless (`telegram-bot/`) or, as an alternative, as a webhook straight to the site; the people's guide is `docs/telegram.md`.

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

## Use it from an AI assistant

Any signed-in person can let an AI assistant that speaks the Model Context Protocol (MCP) act **as them**,
with their role and committees and nothing more, from the *AI assistant access* card under *My profile*.
For Claude it is a connector: paste the tracker's address into Claude's *Add custom connector*, sign in, and
choose *Read only* (chosen for you) or *Read and act* on the consent screen; the card has a step-by-step
tutorial. For Claude Code, VS Code, Cursor, the MCP Inspector or the official SDKs, which cannot sign in,
make an **access key** instead. *Read and act* lets the assistant also request and cancel loans and storage
and, for OSC staff, approve, reject, hand over and record returns.

```sh
claude mcp add --transport http logistics-tracker http://localhost:5173/api/mcp \
  --header "Authorization: Bearer lt_pat_YOUR_KEY"
```

The endpoint is `POST /api/mcp`. It takes a key in a header, or the short-lived token that OAuth sign-in
hands out (authorisation code with PKCE, refresh tokens and dynamic client registration, so a hosted
connector can set itself up). Read [`docs/mcp.md`](docs/mcp.md) for how to connect each client, example requests, what an assistant can and
cannot do, safety advice, limits and troubleshooting. Administrators: switching it off, the rate limit and
cutting off a leaked key are in [`deploy/gcp/README.md`](deploy/gcp/README.md), section 15.

## Deploy it

Production is Google Cloud; Docker Compose is for development only. It is one container on Cloud Run (it serves the
API and the web app), with Cloud SQL, a private Cloud Storage bucket for photos and Cloud Scheduler running the
worker. Terraform ([`deploy/gcp/terraform/`](deploy/gcp/terraform/README.md)) builds it, and every push to `main`
is tested and deployed by GitHub Actions without a stored key (Workload Identity Federation): it migrates the
database, tests a candidate revision, moves traffic only if that passes, and rolls back by itself if the live
check fails. [`deploy/gcp/README.md`](deploy/gcp/README.md) is the operations guide: the first set-up in order,
the Microsoft Entra registration, releases, rollbacks, one-off commands, restores and teardown. It has not been
run against a real Google Cloud project yet, and that guide says exactly what has and has not been checked.

## Working on it

[`AGENTS.md`](AGENTS.md) is the guide for contributors and AI coding agents: the product decisions, the commands,
the commit rules, and an index of the `AGENTS.md` files beside each area's code (architecture, conventions and
gotchas). Read it before changing anything.

```
backend/    Django project (REST API, MCP endpoint, background worker)
frontend/   React SPA
deploy/gcp/ the Google Cloud deployment: image, release script, Terraform and its operations guide
docs/       the AI assistant guide (mcp.md) and the decision log
```

## Licence

Logistics Tracker is free software: you can redistribute it and modify it under the terms of the GNU
General Public License, version 3 or (at your option) any later version (SPDX: `GPL-3.0-or-later`). It
comes with no warranty. See `LICENSE`.

Copyright (C) 2026 NTU Students' Union

The logos in `frontend/public/brand/` are not covered by the GPL. They are the NTU Students' Union's
proprietary marks, under their own licence (`frontend/public/brand/LICENSE.md`): they may be used in this
project and nowhere else. Anyone who runs a copy of the software for anything other than this project must
replace them.
