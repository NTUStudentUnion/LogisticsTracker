# Logistics Tracker: the Telegram bot (`telegram-bot/`)

> **This is one of two ways to host the bot.** The other is a **webhook straight to the site**: Telegram posts every
> update to `POST /api/telegram/webhook`, and the site sends the replies itself, so there is no relay, no
> Telegram Serverless and nothing to deploy to Telegram. If you choose that, you do not need this folder: read
> `deploy/gcp/README.md`, section 17. A bot has one webhook at a time, so the two are alternatives. The site's
> `python manage.py telegram_webhook set` **replaces** the webhook this folder manages, and `npx tgcloud webhook sync`
> (below) is the way back to Serverless.

The bot's code, which runs on [Telegram Serverless](https://core.telegram.org/bots/serverless): JavaScript that Telegram
itself hosts, so there is no server to run for the bot. It is a **relay**. It sends what people write to the bot in
a private chat to the Logistics Tracker's gateway (`POST /api/telegram/gateway`) and does the few things the site
answers with (send a message, edit one, answer a button press: nothing else, and only in that chat). Every rule, permission and reply is on the
site (`backend/apps/telegram/`); the bot keeps no data of its own and has no secret in this repository.

This guide is for whoever sets the bot up and keeps it running. The code and its rules are in
[`AGENTS.md`](AGENTS.md). The people's guide is `docs/telegram.md`, and the site's side (the secret, the switch, the
settings) is in `deploy/gcp/README.md`, "Telegram bot".

```
person -- Telegram -- bot (this folder, on Telegram Serverless) -- POST /api/telegram/gateway --> the site
                                  <-- { "actions": [ sendMessage, ... ] } --
```

## What you need

- A bot made in [@BotFather](https://t.me/BotFather), and its username set on the site (`TELEGRAM_BOT_USERNAME`).
- Node.js 20 or newer on the machine you deploy from (CI uses 24). `npm ci` in this folder installs the one tool the bot
  needs, the Telegram CLI (`@tgcloud/cli`). Nothing from npm runs on Telegram: the sandbox has no npm packages.
- The site running with `TELEGRAM_ENABLED=true` and a gateway secret (below).

## First set-up, in order

### 1. Switch Serverless on and get the CLI access token

In @BotFather: your bot > **Serverless** > turn it on. Then, in the same place, **CLI Access** > **Access token**. It
looks like `app<id>:<secret>` and is **not** the bot's API token (the one the site's worker uses to send notifications).
Treat it like a password: it can replace the bot's code and read what the bot stores.

### 2. Log in and deploy

```sh
cd telegram-bot
npm ci
npx tgcloud login      # paste the CLI access token; it is kept in .tgcloud/credentials (git-ignored)
npx tgcloud status     # lists what will be uploaded
npx tgcloud push       # deploys tgcloud/ and tgcloud.jsonc; never touches a database (the bot has none)
npx tgcloud webhook    # must say "in sync with your deployed handlers"
```

`webhook` shows where Telegram delivers updates and whether the update types it delivers (`message`, `callback_query`,
`my_chat_member`) are exactly the handlers that are deployed. If it says out of sync, `npx tgcloud webhook sync` fixes it. It is also the way back from the site's own webhook (the note at the top): after `telegram_webhook set` the bot's webhook is the site's, and `webhook sync` is what points it at the deployed handlers again. (That has not been run, as no `tgcloud` command has: see the end of this file.)

In CI there is no `login`: the CLI reads the token from the environment variable `TGCLOUD_TOKEN` instead (and it
overrides a saved one). See "Deploying from GitHub Actions", below.

### 3. Give the bot the gateway's address and secret (once)

The bot reads these two settings from its own key-value store (`kv`, key `gateway`) on every update. Nothing is in the
repository or in GitHub: an operator stores them once with the `configure` task. It checks them (an `https://` address
that ends in `/api/telegram/gateway`; a secret of 32 to 512 visible characters, **and not Terraform's placeholder**, see
step 2) and refuses anything else. The relay checks what it reads back the same way, so a placeholder that got in anyway
is treated as "not configured".

1. **Make the secret.** Letters, digits, `-` and `_` only keep the quoting below simple:

   ```sh
   node -e "console.log(require('crypto').randomBytes(36).toString('base64url'))"
   ```

2. **Put it on the site first** (`TELEGRAM_GATEWAY_SECRET`; on Google Cloud, a new version of the Secret Manager secret
   `NAME-telegram-gateway-secret`, then a deploy so that the service reads it; see `deploy/gcp/README.md`, "Telegram
   bot"). Until someone does, the Secret Manager secret holds a **public placeholder** that Terraform put there so that
   the service can start (`placeholder-not-a-secret-add-the-real-value-...`), and the site reads anything that starts
   that way as "not set". `configure` refuses it too: a bot that sent a secret everyone can read in the repository would
   protect nothing. The address is Terraform's output `telegram_gateway_url`, built from the site's public address
   (`PUBLIC_BASE_URL`). Use exactly that one: **a link button in a reply may only lead to the origin of this stored
   address**, so with another host (say the `run.app` address while the site has its own domain) every reply that has a
   "View on the site" button would be refused whole and nobody would see it.

3. **Store both in the bot.** Put the secret in a shell variable, not in the command, so that it does not end up in your
   shell history. Run the CLI **directly** (not through `npx`): npm 12 prints the full command line of `npx` as a
   notice, and that would show the secret in the terminal.

   Bash:

   ```sh
   GATEWAY_URL="$(terraform -chdir=../deploy/gcp/terraform output -raw telegram_gateway_url)"
   read -rs -p "Gateway secret: " GATEWAY_SECRET; echo      # nothing is shown, nothing is saved
   ./node_modules/.bin/tgcloud run tasks/configure "{ url: '$GATEWAY_URL', secret: '$GATEWAY_SECRET' }"
   unset GATEWAY_SECRET
   ```

   PowerShell (Windows PowerShell 5.1 and PowerShell 7):

   ```powershell
   $env:GATEWAY_URL = terraform -chdir=../deploy/gcp/terraform output -raw telegram_gateway_url
   $secret = Read-Host -AsSecureString "Gateway secret"
   $plain = [System.Net.NetworkCredential]::new('', $secret).Password
   .\node_modules\.bin\tgcloud.cmd run tasks/configure "{ url: '$env:GATEWAY_URL', secret: '$plain' }"
   Remove-Variable plain, secret
   ```

   The task returns `{ stored: true, url }` (`run` prints what a task returns), never the secret, and logs nothing. A
   mistake in the settings is a non-zero exit and nothing stored. While it runs, the secret is visible in the process
   list of that machine to anyone who can read it, so do this on your own computer. `run` executes the task with the
   code in this folder, without deploying it, against the bot's real `kv`, so it works before the first `push` as well.

### 4. Try it

Message the bot from a Telegram account that is linked on the site (`docs/telegram.md`). Someone who has not linked gets
the linking handshake. If nothing at all comes back, go to "When it does not answer".

## Deploying from GitHub Actions

`.github/workflows/deploy-bot.yml` deploys on every push to `main` that touches `telegram-bot/` (after the whole CI
passes), and on demand from the Actions tab. It runs `npx tgcloud fetch`, `push` and `webhook` in one step. To switch it on:

1. In the repository's settings, create the environment **`telegram-bot`** (give it required reviewers if you want a
   person to approve each deployment), and in it the secret **`TGCLOUD_TOKEN`** (the CLI access token from step 1).
   Only the step that runs the CLI is given it.
2. Set the repository **variable** `TELEGRAM_BOT_DEPLOY` to `true`. While it is anything else the deploy job is
   skipped (not failed) and the run summary says why.

Things to know:

- **The repository is the source of truth.** The CLI keeps its record of what it last synced in `.tgcloud/`, which is
  not in Git, so a fresh checkout has none, and the CLI refuses to `push` a project "that has never synced" to a bot that
  already has code. The workflow therefore runs `fetch` first (it records the cloud's current revision) and then a plain
  `push`, never `--force`: if someone else deploys between the two the push is rejected and the run fails. But a module
  that someone added or edited in @BotFather before the run is overwritten or removed by it; `push` lists those in the
  run's log. Make changes here, not in BotFather.
- **Only `tgcloud/` and `tgcloud.jsonc` are uploaded.** Tests, this guide and `package.json` are not.
- **Deploying never touches a database, and the bot has none.** Its `kv` (the gateway settings) is untouched by a deploy,
  so you do not run `configure` again after one.

## Rotating the gateway secret

Do this when someone who knew the secret leaves, when it may have leaked, or every so often. The site accepts the old
secret as well while you change over (`TELEGRAM_GATEWAY_SECRET_PREVIOUS`), so nobody is cut off:

1. Make a new secret (step 3.1).
2. On the site: the new one in `TELEGRAM_GATEWAY_SECRET` **and** the current one in `TELEGRAM_GATEWAY_SECRET_PREVIOUS`,
   then deploy (or recreate the service) so that both are accepted.
3. In the bot: run `configure` again with the new secret (step 3.3). It takes effect on the next update.
4. On the site: clear `TELEGRAM_GATEWAY_SECRET_PREVIOUS` and deploy. The old secret now opens nothing.

If the secret has **leaked**, switch the bot off first (next section), then rotate, then switch it on again: whoever holds
the secret can post an update as any linked Telegram account until the site stops accepting it.

## Switching the bot off

Set `TELEGRAM_ENABLED=false` on the site (on Google Cloud, Terraform's `telegram_enabled`, then a deploy). The gateway then
answers `404`, and the bot tells whoever writes "The Logistics Tracker bot is switched off at the moment." at most once a
minute per chat. Nothing is lost: linked accounts stay linked, and switching it on again restores everything.

## Running the tests

```sh
cd telegram-bot
npm test       # node --test: a few hundred tests in well under a second; no network, nothing touches Telegram
```

They run the relay against fake `sdk` objects (`testing/fakes.js`) and load the handlers and the task against a stub
`sdk` module. CI runs them in the `bot` job. `npm ci` installs only the Telegram CLI: the tests need nothing from it.

## When it does not answer

Work down the list.

1. **The site:** is `TELEGRAM_ENABLED` true, and does `POST` to the gateway with the right secret answer `200`
   (`backend/apps/telegram/AGENTS.md`, "Trying it by hand")? A `401` from the site is *silent* in the chat, because only an
   operator can fix a wrong secret; the bot logs `relay: gateway status 401`.
2. **The bot's settings:** the bot logs `relay: gateway is not configured` and says nothing when the `gateway` key is
   missing or invalid. Run `configure` (step 3).
3. **Some replies arrive and some do not:** the relay refuses a reply whole when it has anything outside its whitelist
   (`relay: actions refused <n>`). The usual cause is a link button ("View on the site") whose address is not the origin
   of the stored gateway address: store the site's public address (step 3.2). The rules are in `AGENTS.md`, rule 4.
4. **The webhook:** `npx tgcloud webhook` must say "in sync" and show no last error. `webhook sync` repairs it.
5. **The deployment:** `npx tgcloud fetch` then `npx tgcloud status` shows whether what is deployed is what is in Git.
6. **The bot's own log.** The documentation shows console output only for `tgcloud run` and for a test run in @BotFather. It
   does not say where the output of live updates goes, so whether `relay: ...` lines can be read in production is
   **unknown** (below).

What the bot says by itself, and only for the reasons given: "The Logistics Tracker bot is switched off at the moment."
(the site answered `404`; for a message or a button press) and "Sorry, something went wrong. Please try again in a
moment." (the site failed, `5xx`, or did not answer, or answered something that is not the contract; for a message only).
Each at most once a minute per chat. Everything else the person sees is the site's reply.

## What has not been verified

Nothing here has run on Telegram: there were no credentials, and `tgcloud login`, `push`, `run` and `webhook` were never
run. What was checked is the relay's logic against fakes, the workflows with actionlint and the repository's own tests, and
that the Telegram CLI's source says what this guide relies on. Specifically **unknown** until someone does it for real:

- That the code deploys and the handlers run. The documented rules were followed (the module system, `ctx.update`,
  `sdk` imports by name, no timers, no npm); the tests check them from the source.
- The platform's limits: how long a handler may run, how long `fetch` waits for the site, how many updates run at once
  for a chat (the site de-duplicates by `update_id`, and a person's messages are counted per minute, but the order of
  two quick messages is not known), and whether a handler that throws is run again (the relay never throws, on purpose).
- Whether `api.sendMessage` and `api.editMessageText` accept the nested `reply_markup` (the keyboards) and
  `link_preview_options` as the site sends them. The Bot API takes both as JSON and the documentation says every method works,
  but it shows nested objects only for files. If a keyboard does not appear, look here first.
- Whether `crypto.subtle` exists. The relay does not need it (the site authenticates with the shared secret, and the
  sandbox documents no secret store).
- Where the output of `console.error` goes for a live update, and for how long it is kept.
- That the deploy workflow works on GitHub: the `fetch` then `push` sequence follows from reading the CLI's source
  (version 0.3.0), and a CLI release that changes it is exactly what the `npm` entry in `.github/dependabot.yml` is set
  to bring to a pull request of its own.
- That the documented `configure` commands behave as shown on every shell. The PowerShell 5.1 quoting was checked with a
  stand-in program through the same `.cmd` shim; the Bash line was not run through a real CLI.
