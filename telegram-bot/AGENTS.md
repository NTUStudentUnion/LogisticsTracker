# Telegram bot (`telegram-bot/`)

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

The answer is `200` with `{"actions": [{"method": "sendMessage" | "editMessageText" | "answerCallbackQuery" |
"deleteMessage", "params": { ...Bot API parameters... }}, ...]}`, at most five. What the relay does with each status:

| The site answers | The relay |
|---|---|
| `200` with `actions` | runs the actions that pass the checks below, in order |
| `200` that is not that (not JSON, no `actions` list) | treats it as the site failing (as a `5xx`) |
| `401` (wrong secret), `413`, `429`, any other status | says nothing to the person; logs `relay: gateway status <n>` |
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
| 4. **Defence in depth** on what the site asks: only the four methods; `params` an object; `chat_id` of `sendMessage`, `editMessageText` and `deleteMessage` **equal to the chat the update came from** (a number: a string is refused) and no `inline_message_id`; `answerCallbackQuery.callback_query_id` equal to this update's; at most five actions (the first five are looked at, the rest are refused); a `BotApiError` (or any error) on one action is logged as a code and the rest still run | `validateActions`, `runActions` | "the actions the site asks for" |
| 5. **Configuration is not in the repository**: `kv` key `gateway` holds `{url, secret}`, stored by the `configure` task, which validates (an `https://` address ending in `/api/telegram/gateway`; a secret of 32 to 512 visible characters) and never logs the secret. The relay checks it again and does nothing (one log line) when it is missing or invalid | `config.js` (`gatewayProblem`, `saveGateway`), `readGateway` | `configure.test.js`; "configuration" |
| 6. **Never log** a message's text, a name, the secret or the header: `console.error` gets short codes and status numbers only (`relay: gateway status 404`, `relay: action failed sendMessage BotApiError 403`) | all of it; `describe` turns a failure into a class name and a code | "what is written to the log" |
| 7. **One `fetch` per update**: no retries | `forward` | "the request to the site" |
| 8. **Never throws**: a failure is logged as a short code and the update is let go (the site de-duplicates by `update_id`, but whether the platform runs a throwing handler again is unknown) | `relay` | "relay() never throws" |

Where the brief was silent, these were decided (change them only with the reason): `413` is silent like `429`; a `404`
reaches a person who pressed a button as well as one who wrote, and never a block (`my_chat_member`); a flood counter
that fails lets the update through; the two notices are separate kinds; `my_chat_member` is flooded-checked and
forwarded like the others; a sender without `is_bot` is treated as a person.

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
  list for the runtime. That is why the gateway address is checked with a regular expression and not `new URL`.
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
chat run one at a time; whether the platform runs a handler that throws again; whether `crypto.subtle` or `URL` exist; where
the output of `console.error` goes for a live update; whether `import { ... } from 'sdk'` of `fetch`, `api`, `kv`, `cache`
and `BotApiError` together behaves as the documentation's examples (it should: each is documented); whether `ctx.update`
carries every field of a real update; that `my_chat_member` is delivered (the webhook's `allowed_updates` should include it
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
