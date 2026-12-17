# Telegram bot (`telegram-bot/`)

> **This relay is one of two ways to host the bot.** The other, added on 17 Dec 2026, is a **webhook straight to the
> site** (`POST /api/telegram/webhook`): Telegram posts to the site, which sends the replies itself, so it needs no relay
> and nothing in this folder. A bot has one webhook at a time, so the two are alternatives. Read
> `backend/apps/telegram/AGENTS.md`, "Webhook mode", and `deploy/gcp/README.md`, section 17, for that way. Two things touch
> this folder: the site's `replies.py` carries a **port of rule 4 below** (the whitelist of what the site may make the
> bot say), so a change to that rule is a change in both places; and `telegram_webhook set` replaces the webhook this
> folder's `tgcloud webhook` manages (`npx tgcloud webhook sync` puts it back). Nothing else here changes.

Orientation for coding agents (and people) working in this folder. The operator's guide (set-up, deploying, rotating
the secret) is [`README.md`](README.md). The site's side of the contract is `backend/apps/telegram/AGENTS.md`, "The
gateway". Keep all three equal: a change to the request, the response or a status is a change to both sides, in
one commit.

## What this is

The bot's code, for [Telegram Serverless](https://core.telegram.org/bots/serverless): JavaScript modules that run in a V8
sandbox on Telegram's infrastructure. It is a **thin relay**. For each update from a private chat it makes one `POST` to
the site's gateway and runs the small list of reply actions that comes back. **It holds no business logic, no user data
and no secret in the repository**: who a person is, what they may do, every command and every reply live in
`backend/apps/telegram/`. If you are about to teach the bot a command, you are in the wrong folder.

At runtime a module can see exactly two things: the platform's `sdk` and the other modules of this project. No npm
packages (so no dependency here ships), no filesystem, no timers (`setTimeout` does not exist), no Node globals, outbound
HTTP only through `sdk`'s `fetch`. The one npm package in `package.json` is the deploy CLI, as a dev dependency.

## The contract with the site

`POST <url>` where `<url>` is the site's `https://<site>/api/telegram/gateway`, with the headers
`Authorization: Bearer <secret>` and `Content-Type: application/json` and **exactly** these bodies (never a name, never
anything else Telegram sends):

```
message         {"update_id": n, "message": {"message_id": n, "date": n, "text": "<=4096 chars",
                  "from": {"id": n, "username": "optional"}, "chat": {"id": n, "type": "private"}}}
callback query  {"update_id": n, "callback_query": {"id": "str", "data": "<=64 chars",
                  "from": {"id": n, "username": "optional"},
                  "message": {"message_id": n, "chat": {"id": n, "type": "private"}}}}
my_chat_member  {"update_id": n, "my_chat_member": {"from": {"id": n}, "chat": {"id": n, "type": "private"},
                  "new_chat_member": {"status": "kicked" | "member" | ...}}}
```

The answer is `200` with `{"actions": [{"method": "sendMessage" | "editMessageText" | "answerCallbackQuery",
"params": { ...Bot API parameters... }}, ...]}`, at most five. There is no `deleteMessage`: the site never uses it, and a
relay that can delete messages is one more thing a taken-over site could do. The parameters are whitelisted too (rule 4
below): `sendMessage` takes `chat_id`, `text`, `parse_mode` (only `HTML`), `reply_markup` (an inline keyboard) and
`link_preview_options` (only `is_disabled`); `editMessageText` the same plus `message_id`; `answerCallbackQuery`
`callback_query_id`, `text` and `show_alert`. What the relay does with each status:

| The site answers | The relay |
|---|---|
| `200` with `actions` | runs the actions that pass the checks below, in order |
| `200` that is not that (not JSON, no `actions` list) | treats it as the site failing (as a `5xx`) |
| `401` (wrong secret), `411`, `413`, `429`, any other status | says nothing to the person; logs `relay: gateway status <n>` (a `411` there means the site was sent neither a `Content-Length` nor a chunked body; a `413`, a body over 64 KB) |
| `404` (the bot is switched off on the site) | tells a message or a button press "The Logistics Tracker bot is switched off at the moment."; not a block |
| `5xx`, no answer at all | tells a **message** "Sorry, something went wrong. Please try again in a moment."; nobody else |

Both notices are sent at most once a minute **per chat and kind** (`cache.add('notice:<kind>:<chat>', 1, {ttl: 60})`).

## The rules, and where each is implemented and tested

All the logic is in `tgcloud/lib/relay.js` (and `config.js`). `relay.js` imports nothing from `sdk`: `relay(sdk, update)` is
given `{ fetch, api, kv, cache, BotApiError }` by `lib/sdk.js`, so Node can run it against fakes.

| Rule | Where | Test (`test/`) |
|---|---|---|
| 1. Forward only updates from a **private chat** and not from a bot; a `message` only with a string `text`; ignore everything else, silently (no log, no counter) | `minimise` (`person`, `isPrivate`) | `relay.test.js`, "updates that are ignored silently" (a table of cases, including a "group" with a person's id) |
| 2. **Minimise**: send only the fields above; the username only when there is one; text cut at 4096, button data at 64 | `minimise` | "minimising an update" |
| 3. **Flood control** before the site is called: `cache.incr('flood:' + from.id, 1, {ttl: 60})`, over 40 a minute is dropped silently. It **fails open** (a counter that cannot be read lets the update through, because the site has its own limit) | `withinFloodLimit` | "flood control" |
| 4. **Defence in depth** on what the site asks. A taken-over site (or a bug in it) can still only talk to the person who just wrote, with a short list of things it may say: **methods** `sendMessage`, `editMessageText`, `answerCallbackQuery` only; **parameters** whitelisted per method (above), any other key refuses the **whole action**: `text` a string (a message must have one), `parse_mode` only `"HTML"`, `link_preview_options` only `{is_disabled: boolean}`, `show_alert` a boolean, an edit's `message_id` a positive safe integer; **chat**: `chat_id` of a message or an edit **equal to the chat the update came from** (a number: a string is refused; `inline_message_id` is not a key at all); `answerCallbackQuery.callback_query_id` equal to this update's; **buttons**: `reply_markup` only `{inline_keyboard: [[button, ...], ...]}`, at most 20 rows of 8, each button exactly `text` plus **one** of `callback_data` (a string, at most 64 characters) or `url`, and a `url` must be **the gateway's own origin** (`originOf(config.url)`, `https://host[:port]`) either alone or followed by `/...`, so `web_app`, `login_url`, `switch_inline_query`, another host, a look-alike such as `https://<site>.evil.example/x` and `http://` are all refused; at most five actions (the first five are looked at, the rest are refused). A refused action never stops the others. A `BotApiError` (or any error) on one action is logged as a code and the rest still run | `validateActions` (`validParams`, `validMarkup`, `validButton`, `originOf`), `runActions` | "the actions the site asks for": "parameters", "buttons", `originOf()`, "links, end to end" |
| 5. **Configuration is not in the repository**: `kv` key `gateway` holds `{url, secret}`, stored by the `configure` task, which validates (an `https://` address ending in `/api/telegram/gateway`; a secret of 32 to 512 visible characters) and never logs the secret. **The placeholder is refused**: Terraform fills the site's empty secret with the public text `placeholder-not-a-secret-add-the-real-value-...`, and the site reads any secret that *starts* `placeholder-not-a-secret` as "not set" (`backend/config/settings.py`); `gatewayProblem` refuses the same prefix with a fixed reason that does not echo the value (a real secret that merely contains the words is fine). The relay checks the stored value again and does nothing (one log line) when it is missing or invalid, so a stored placeholder is "not configured" | `config.js` (`gatewayProblem`, `saveGateway`), `readGateway` | `configure.test.js` ("the deployment placeholder"); "configuration" |
| 6. **Never log** a message's text, a name, the secret or the header: `console.error` gets short codes and status numbers only (`relay: gateway status 404`, `relay: action failed sendMessage BotApiError 403`) | all of it; `describe` turns a failure into a class name and a code | "what is written to the log" |
| 7. **One `fetch` per update**: no retries | `forward` | "the request to the site" |
| 8. **Never throws**: a failure is logged as a short code and the update is let go (the site de-duplicates by `update_id`, but whether the platform runs a throwing handler again is unknown) | `relay` | "relay() never throws" |

Where the brief was silent, these were decided (change them only with the reason): `411` and `413` are silent like `429`; a `404`
reaches a person who pressed a button as well as one who wrote, and never a block (`my_chat_member`); a flood counter
that fails lets the update through; the two notices are separate kinds; `my_chat_member` is flooded-checked and
forwarded like the others; a sender without `is_bot` is treated as a person.

**What rule 4 does not cover** (known limits, not bugs): a link in the **text** of a message. Plain URLs in text are made
clickable by Telegram whatever the relay does, and `parse_mode: "HTML"` also allows `<a href="...">`, which can hide where a
link goes; only buttons are restricted to the site's origin. `callback_data` is limited to 64 **characters** here and to 64
**bytes** by Telegram: a longer multi-byte value passes the relay and is refused by Telegram (a `BotApiError`, logged as a code,
and that message is not delivered; the site's own `btn` counts bytes, so it does not send one). A link button leads to the origin of the **stored gateway address**, so that address must be
the site's public one (Terraform's `telegram_gateway_url`, built from `PUBLIC_BASE_URL`): configured with another host (say the
`run.app` address while the site is on its own domain) every reply that carries a "View" button is refused whole, with only
`relay: actions refused <n>` in a log nobody may be able to read (below).

**Checked by mutation.** Rules 4 and 5 were checked with 48 deliberate breaks to `relay.js` and `config.js` (a `web_app`,
`login_url` or `switch_inline_query` button allowed; the origin check skipped, empty, or a prefix match without the `/`; the bare
origin refused; extra keys allowed on a button, a markup or an action; each parameter check dropped in turn (`text`, `parse_mode`,
`link_preview_options` and its keys, `message_id`, `show_alert`); the 64-character, 20-row and 8-button limits widened;
`deleteMessage` re-added; `forward` passing no origin, or `originOf` returning the whole address or accepting `http`; the placeholder
check dropped, exact-only, anywhere-in-the-secret, case-insensitive, a shorter or a longer prefix, or echoed in the reason).
Each fails the suite except one **equivalent** mutant: removing the explicit `'inline_message_id' in params` test in
`validateActions`, which the parameter whitelist makes unreachable (`inline_message_id` is not a key of any method, so it
refuses the action first). Two survived on the first run and were closed with tests: a row that is a string or `null` (it
made the check throw and so lose the whole answer instead of refusing one action), and a placeholder prefix cut short. The
runner is not kept in the repository; to repeat it, break a line, run `npm test`, and put the line back.

## Layout

```
package.json  package-lock.json   private; "type": "module"; the deploy CLI as the only (dev) dependency
tgcloud.jsonc                     no "static" block (no Mini App); "schedules": {} (none, and it removes any made by hand)
tgcloud/                          the only folder that is deployed (only .js files in it, and tgcloud.jsonc)
  schema.js                       empty on purpose: the bot keeps no data in the database
  handlers/message.js, callback_query.js, my_chat_member.js   five lines each: relay(sdk, ctx.update)
  lib/relay.js                    all the logic (no import of 'sdk')
  lib/config.js                   the gateway settings: validation and storage (no import of 'sdk')
  lib/sdk.js                      the one place that imports 'sdk' (named imports, as the documentation shows)
  tasks/configure.js              run by an operator, once; stores the gateway settings in kv
test/                             node:test: relay.test.js, configure.test.js, wiring.test.js
testing/fakes.js                  the fake sdk, update builders and a console recorder (not under test/: see Gotchas)
README.md  AGENTS.md  .gitignore  (.tgcloud/ and node_modules/ are ignored)
```

A new file under `tgcloud/handlers/` changes which update types Telegram sends to the bot (the platform builds the
webhook's `allowed_updates` from the deployed handlers), so `wiring.test.js` lists exactly the three handlers and fails on a
fourth. A new update type is a change to `minimise`, the contract on both sides, and that list.

## Commands

```sh
cd telegram-bot
npm ci                 # the deploy CLI, exactly as the lock file says (CI runs this with --ignore-scripts)
npm test               # node --test: everything in test/, no network, nothing touches Telegram
npx tgcloud status     # (needs login or TGCLOUD_TOKEN) what would be deployed
npx tgcloud push       # deploy; see README.md for who does that, and how CI does it
```

`node --test` finds `test/*.test.js` by itself. **Do not** write `node --test test/` (below). Never run `tgcloud run`,
`push`, `login` or `webhook` casually: they talk to the real bot. In particular `tgcloud run handlers/message ... --ctx
'{ update: ... }'` runs the handler for real: it posts to the real gateway with the real secret and answers through the
real Bot API.

CI (`.github/workflows/ci.yml`, job `bot`): `npm ci --ignore-scripts` (proves the lock file matches `package.json`), then
`npm test`, on Node 24. Deploying is `.github/workflows/deploy-bot.yml` (on a push to `main` that touches
`telegram-bot/`, only while the repository variable `TELEGRAM_BOT_DEPLOY` is `true`).

## Rules of the platform that the tests enforce (`wiring.test.js`)

- Import the SDK by name (`'sdk'`); import your own modules by **relative path with the `.js` extension**, and never from
  outside `tgcloud/`. Only `lib/sdk.js` and `tasks/configure.js` import `'sdk'`.
- A module's `export default` is what the platform calls: a handler gets `(payload, ctx)` with `ctx.update` the raw
  `Update`; a task gets `(input, ctx)`. `handlers/`, `tasks/` are flat; `lib/` may nest; `schema.js` is one file.
- No timers, `require`, `process`, `Buffer`, `URL`, `crypto` and no other Node or web global that the documentation does not
  list for the runtime. That is why the gateway address is checked with a regular expression and not `new URL`, and why
  `originOf` cuts the origin out of it with one too (it is only ever given an address `gatewayProblem` has accepted).
- A "plain object" check is `typeof x === 'object' && x !== null && !Array.isArray(x)`, not a prototype comparison: it is not
  known whether objects given to a module come from the same realm.
- Style: plain modern JavaScript, ES modules, small functions, British English in comments and docs. Keep these files
  ASCII (Windows PowerShell 5.1's `Get-Content` and `Set-Content` rewrite UTF-8 as mojibake; use the editor tools).

## What is known about the runtime, and what is not

Known, because the documentation says so (https://core.telegram.org/bots/serverless, CLI 0.3.0): the module system above;
`api.<method>(params)` returns the unwrapped result and throws `BotApiError` (`.code`, `.description`, `.method`,
`.parameters`); `fetch` resolves for any HTTP status and rejects only for network errors, reads the body as text
(`res.json()`), caps the response at 30 MB and follows redirects; `kv` and `cache` hold JSON values up to 64 KB under keys of
1 to 128 characters from `A-Za-z0-9_-.:/`, with `ttl` from 1 second to 30 days, `incr`'s `ttl` applying **only when it creates
the key** (so the flood limit is a fixed window from the first update, not a sliding one), `add` writing only if the key
is absent, and `cache` free to lose a value at any moment (a lost counter lets a person send more, a lost notice marker
repeats a notice: both are acceptable); a `kv` read can be a moment behind a write; a task runs at most once; deploying
never touches a database; `TGCLOUD_TOKEN` is what the CLI reads in CI.

**Unknown, and this code has never run on Telegram Serverless** (there were no credentials; `tgcloud login`, `push`, `run`
and `webhook` were never run): the time limit of a handler; how long `fetch` waits for the site; whether updates of one
chat run one at a time; whether the platform runs a handler that throws again; **whether `fetch` sends a `Content-Length` or
`Transfer-Encoding: chunked` for the string body the relay gives it** (the documentation does not say; the relay sets neither
header, because it cannot be shown that setting `Content-Length` by hand is safe in that runtime, and the gateway accepts both,
`backend/apps/telegram/AGENTS.md`, "The gateway": only a request with neither gets a `411`, which the relay logs as
`relay: gateway status 411`); whether `crypto.subtle` or `URL` exist; where
the output of `console.error` goes for a live update; whether `import { ... } from 'sdk'` of `fetch`, `api`, `kv`, `cache`
and `BotApiError` together behaves as the documentation's examples (it should: each is documented); whether `ctx.update`
carries every field of a real update; whether `api.sendMessage` and `api.editMessageText` take the nested `reply_markup` and
`link_preview_options` objects as the site sends them (the Bot API takes them as JSON and the documentation says any method
and its parameters work, but it shows nested objects only for files); that `my_chat_member` is delivered (the webhook's `allowed_updates` should include it
once the handler is deployed: `npx tgcloud webhook` shows it). The first real deployment should be watched, and this file
and `docs/verification.md` updated with what was seen.

## Gotchas

- **`node --test test/` fails on current Node.** A directory argument is no longer accepted: the run ends with
  `Cannot find module '.../test'` (seen on Node 24.18). Use `node --test` (which finds `test/*.test.js`), as the
  `test` script and CI do. The shared fakes are in `testing/`, not `test/`, because `node --test` would run everything under
  `test/` as a test.
- **`makeSdk({ config: undefined })` is a bot that was never configured**; leaving `config` out gives it a valid one. (A
  destructuring default would have hidden the difference.)
- **CI cannot `push` without `fetch` first.** `.tgcloud/` (the CLI's record of the last revision) is git-ignored and so is
  missing from a checkout, and CLI 0.3.0's `push` refuses to touch a bot that has code if the project "has never synced"
  (`deploy.js`). The workflow runs `fetch`, then `push`; the consequence (the repository wins over edits made in
  @BotFather) is explained in `README.md`.
- **`npx tgcloud ...` echoes its arguments** in an npm 12 notice. The one command that has the secret in it
  (`tgcloud run tasks/configure`) is therefore documented with the binary called directly.
- **The handlers must stay trivial.** A rule that is not in `lib/relay.js` is a rule that has no fake-SDK test.
- **Windows and `.cmd`.** A command line that Git Bash or PowerShell hands to `npx.cmd` is split on spaces unless it is one
  quoted argument; the `configure` example uses single quotes inside the JSON5, which both shells pass through intact.
