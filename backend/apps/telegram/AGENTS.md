# Telegram app (`backend/apps/telegram`)

The Telegram bot's side of the site: linking a person's Telegram account, the gateway the Serverless bot calls, what the bot does for a linked person, and the Telegram copy of every notification. The conventions every backend app follows are in `backend/AGENTS.md`; the bot's own code (the relay that runs on Telegram Serverless) is in `telegram-bot/AGENTS.md`; running it on Google Cloud is `deploy/gcp/README.md`, "Telegram bot".

## The shape of it

```
person ─Telegram─▶ Telegram Serverless (telegram-bot/: a thin relay, no rules, no data)
                         │  POST /api/telegram/gateway   Authorization: Bearer <gateway secret>
                         ▼
                   this app: who is it? what may they do? do it, as them, through the MCP tools
                         │  {"actions": [sendMessage, editMessageText, answerCallbackQuery, ...]}
                         ▼
                   the relay runs exactly those actions, in that chat, and nothing else

site worker ─Bot API sendMessage (bot token)─▶ the person (reminders, every email event, as a summary)
```

The owner chose this on 16 Dec 2026 (`docs/decisions.md`, "The Telegram bot"): the bot runs on **Telegram Serverless**, a thin relay with all the logic in Django; **push** delivery of notifications from the worker (the bot token lives in the worker only); a Telegram copy of **every** email event, as a privacy-reduced summary; **read only first**, Read and act a deliberate choice; unlinked people get short rate-limited help; **both** code directions and Telegram login for linking; a mismatched typed handle is for the person to settle.

| File | Role |
|---|---|
| `models.py` | `TelegramAccount` (one per person, the numeric Telegram id is the identity; `access` read or read_write; `can_message`), `LinkChallenge` (a code being set up), `Pending` (a confirmation), `Conversation` (a guided request in progress), `SeenUpdate` (handled `update_id`s), `TelegramPreference` (a category chosen on or off for Telegram), `TelegramMessage` (the outbox). |
| `codes.py` | One-time codes and the `t.me` token; keyed digests. No database. |
| `linking.py` | **All the linking rules**: the REST API, Telegram login and the bot cannot disagree. Also the typed-handle rules, username drift, access, unlinking. |
| `oidc.py` | "Log in with Telegram" (OpenID Connect, code flow with PKCE, run on the server). |
| `api.py`, `views.py` | The Profile page's endpoints (`/api/v1/me/telegram/...`, session only) and the OIDC return view. |
| `gateway.py`, `updates.py` | The bot's endpoint and the strict reading of what it sends. |
| `dispatch.py`, `flows.py`, `render.py` | What the bot does: routing, commands, confirmations, guided requests, and the text and buttons it answers with. |
| `principal.py` | `TelegramPrincipal`: how a linked account runs the MCP tools, and `call(...)`. |
| `notify.py`, `outbox.py`, `botapi.py` | The Telegram copy of notifications, the outbox and its delivery, the Bot API client. |
| `limits.py`, `logfilters.py`, `jobs.py` | Request limits, the token-redacting log filter, the daily housekeeping job. |

## Linking (`linking.py`, `oidc.py`)

One Telegram account per person and one person per account (a unique id each way; a clash is a `409` `telegram_taken`/`linked`). The identity is the **numeric Telegram id**; the username is only what Telegram last said and is cached (`sync_username` follows renames). Three ways in, all ending in `link_account`:

1. **A code the bot sends, started on the site.** `start_site_link` makes a challenge and a `https://t.me/<bot>?start=<token>` address (192 random bits; only a digest is stored). Pressing Start sends `/start <token>`; `bind_start_token` fixes that Telegram account to the challenge and returns an eight-digit code for the bot to send; the person types it on the site (`verify_code`), is **shown which Telegram account it was**, and confirms (`confirm_link`). A token presented by a second account is refused, so a forwarded link cannot be taken over.
2. **A code the bot gives, started in Telegram.** `/link` makes a challenge for that account and returns a code; the person types it on their Profile page and the same two steps follow. Codes are looked up by value, so no two live ones are alike.
3. **Telegram login** (`oidc.py`): the OpenID Connect code flow with PKCE. The state, nonce and verifier live in the person's **session**; the callback checks the same signed-in person, the same state (constant time) and a flow under ten minutes old, exchanges the code from the server with the client secret, and verifies the ID token completely (RS256 or ES256 only, issuer `https://oauth.telegram.org`, audience our client id, expiry, and the nonce when Telegram echoes it) against Telegram's keys, cached for an hour and renewed once on an unknown `kid`. The account is the numeric `id` claim (not `sub`). The scope includes `telegram:bot_access`, so the bot may write first. **None of it has run against Telegram**: the tests stub the three endpoints from its documentation.

**Codes.** Eight digits, an **HMAC** digest keyed from `SECRET_KEY` (a bare hash of eight digits could be reversed), single-use, **ten minutes**, **five wrong guesses** end a site challenge, and **ten tries in fifteen minutes** per person across challenges (a bot-started code is looked up by value, so guessing must be limited whatever the challenge). Asking for a link is limited too (five in ten minutes per person, and per Telegram account for `/link`).

**The typed handle (`User.telegram`)** stays editable. It is *verified* exactly while it equals the linked account's username (`handle_state`: `none`, `unverified`, `verified`, `mismatch`), which is derived, never stored. Linking **fills a blank handle** from the username, **keeps a matching one** (taking Telegram's capitals), and **leaves a different one alone** and reports `mismatch`, which the person settles (`choose_handle`: take Telegram's, or keep theirs and stay unverified). A verified handle follows a rename. An account with no username links (the id is the identity) and leaves the handle as typed.

**Refusals are answered, not raised.** The project's exception handler rolls the request's transaction back for a domain error, which would undo the count of wrong guesses and the rate-limit charge. So `api.TelegramBase.handle_exception` answers a `DomainError` itself, and the services raise a refusal only **after** their own transaction has committed (`verify_code` settles the outcome inside, raises outside). `test_api.TestWrongGuessesAreCountedForReal` runs it with real transactions and was checked to fail without either.

**Ending a link** (`unlink`): the person on the site or with `/unlink` (a confirmation), or an administrator with `users.manage` (`POST /api/v1/users/{id}/unlink-telegram/`, the may-only-manage-what-you-hold rule applies). Pending messages for that chat are cancelled, confirmations and conversations dropped, and a note that it was unlinked is still sent. Deactivating a person does not unlink them but ends everything: the bot treats an inactive person as a stranger who is told so.

## The gateway (`gateway.py`)

`POST /api/telegram/gateway` (and with a trailing slash: no redirect, it would drop the header), plain Django, not in the OpenAPI schema. In order, cheapest and least informative first:

1. `TELEGRAM_ENABLED` false: **404**. 2. Not `POST`: 405. 3. **The gateway secret**: `Authorization: Bearer <secret>` compared in constant time (SHA-256 digests, every configured secret compared) with `TELEGRAM_GATEWAY_SECRET` and `TELEGRAM_GATEWAY_SECRET_PREVIOUS` (rotation); none configured is a **503 and an error in the log** (fails closed); anything else one identical **401**. 4. `Content-Length` required (411), at most 64 KB (413 before it is read), a JSON object (400). 5. The update is parsed strictly (`updates.parse`, 400 if malformed); **only a private chat with a person gets anything**: groups, channels, bots, a sender who is not the chat, and non-text messages are acknowledged with no actions. 6. **Rate limit** per Telegram account, `TELEGRAM_RATE_LIMIT_PER_MINUTE` (30), counted in PostgreSQL and committed by itself (the view is `non_atomic_requests`; `limits.py` reuses the MCP counter): 429. 7. **De-duplication**: `update_id` is recorded in the same transaction as the handling, so a repeated delivery does nothing and a failure (a 500, nothing shown) leaves it unrecorded so a retry is handled.

Responses are `{"actions": [...]}` with at most five of `sendMessage`, `editMessageText`, `answerCallbackQuery` (and `deleteMessage`), `Cache-Control: no-store`. The relay runs only those methods and only in the chat the update came from, so even a compromised site cannot make the bot do anything else. **What is logged** is the kind of update and the number of actions, never text, a name or the secret.

## What the bot does (`dispatch.py`, `flows.py`)

1. **Who.** The Telegram id is looked up among linked accounts. An id that is **not linked** gets only the handshake (`/start <token>`, `/link`) and, **three times in ten minutes**, a few words pointing to the site; after that, silence, and nothing is ever looked up. A button from such an account gets "Link your account first". A linked person whose site account is **not active** is told so (same limit) and nothing else. `my_chat_member` updates keep `can_message` true or false.
2. **What they may do** is never decided here. Every lookup and change goes through the **MCP tools** (`principal.call`, which runs `McpServer(TelegramPrincipal(account)).call_tool`), so permissions (the person's *current* role, narrowed to the read-only codes for a read account), committee scoping, validation, the audit entry (`via` `Telegram: <id>`, which the audit page shows as "via Telegram") and the emails are the ones the site and the assistants already have. `registry.ToolContext.via` takes a `via_label` from the principal for this. A tool the person may not use is refused by the same rule that hides it from an assistant. The bot has **no tool for people, roles, settings, keys or the audit log**, as an assistant has none.
3. **What was said** is never run. Text is matched against a fixed command list (`/help`, `/me`, `/dashboard`, `/loans`, `/loan`, `/storage`, `/entry`, `/stored`, `/find`, `/request`, `/unlink`, `/cancel`, `/link`); anything else is an answer to the question the bot last asked (a conversation), or "I did not understand". A button's data is only a request: it is checked again, as the person, when pressed.

**Nothing changes without a confirmation tap** (`flows.ask_confirm`, `confirm_pressed`). A change ends in a `Pending` row bound to the chat, used once, **ten minutes**, holding the tool and its arguments; showing a new one withdraws any other still waiting. Pressing Confirm claims it in one `UPDATE` (a double tap or a replay does nothing, another chat's press does nothing, a late press does nothing) and then runs the tool as the person. "Burn first, then judge": the claim stays even if the tool then refuses. A person on **read-only access** is stopped before they are asked anything (the buttons are not even drawn, because the cards' `actions` come from the same read-only permissions) and again by the tool. **Read and act is the person's own choice on their Profile page**, default read only; changing it is audited (`telegram.access_changed`) and told to the chat.

**Guided requests** (`flows.py`) are small forms in a `Conversation` row (one per chat, **fifteen minutes** of patience): a loan (committee, equipment search and quantities, dates, contact, purpose), a storage request, a reason for a rejection, and a return (line, quantity, condition). A form never writes anything: its end is the summary and the confirmation above. Dates are read as `today`, `tomorrow`, `+3`, `2026-11-03`, `3 Nov`, `3/11`.

**The Approve and Reject buttons on an alert** (`notify.buttons`) carry `a:l:<id>:approve` and so on. They are not authority: pressing one runs the same `begin_action`, which needs Read and act, the loan's own `actions` flag for this person, and a confirmation.

## Notifications on Telegram (`notify.py`, `outbox.py`, `botapi.py`)

`apps.notifications.service.send` hands every notification it turns into email to `notify.mirror`, which queues a Telegram copy for each recipient who is linked, can be messaged, holds the category's permission and has not switched that category off **for Telegram** (`TelegramPreference`; the default is on; chosen separately from email, in Settings). Transactional mail (invitations) is not mirrored. `mirror` never raises and uses a savepoint, so it can never take the email or the change down.

**A copy is a summary** (`notify.summary`): the subject as the title, the first two paragraphs, only the rows on `SAFE_LABELS` (reference, committee, items, dates, counts: never the purpose or remarks people typed, never a contact), and any note cut to 250 characters, with a **View** button (only when the site is https). A row whose label is not on the list is left out, so a new event cannot start sending something new to Telegram without someone deciding it should (a test checks Purpose, Remarks, contacts and an unlisted label stay out). New requests also carry **Approve** and **Reject**.

**Delivery** is `outbox.deliver_pending`, called by `run_worker` in the same pass as email: one message at a time, claimed `FOR UPDATE SKIP LOCKED`, at-least-once, retried with the email schedule (2, 4, 8, 16, 32 minutes, six attempts). A `429` waits as long as Telegram says; a `403` (blocked) or `400 chat not found` is final and sets `can_message` false (the Profile page says so; a person who writes to the bot is reachable again); any other `4xx` is final; Telegram's own trouble is retried. **The bot token is in the URL of every Bot API call, so the URL never leaves `botapi.py`**: every failure is re-raised as a `TelegramRefused` or `TelegramUnreachable` that carries a description and not the address, and `logfilters.RedactBotTokens` (on the `console` and `django.server` handlers) rewrites `bot123:AbC...` in a message or a traceback. Only the **worker** is given the token; the web service queues and never sends.

**How long it is kept** (`jobs.housekeeping`, daily, in batches): sent and cancelled messages 120 days, failed ones 180, **pending ones never**; expired challenges, confirmations and conversations a day after they expire; handled update ids two days.

## Settings (`config/settings.py`, `.env.example`)

`TELEGRAM_ENABLED` (the kill switch, default **off**), `TELEGRAM_BOT_USERNAME`, `TELEGRAM_GATEWAY_SECRET` and `_PREVIOUS` (web service; at least 32 characters), `TELEGRAM_BOT_TOKEN` (worker only), `TELEGRAM_OIDC_CLIENT_ID` and `_SECRET` (web service; blank leaves Telegram login off, the code ways stay), `TELEGRAM_RATE_LIMIT_PER_MINUTE` (30; 0 turns it off). Blank means the default; anything that is not a clear answer stops start-up. The shared settings module cannot require every secret (each workload holds only its own), so a missing one fails closed where it is used (the gateway answers 503, delivery waits and says why). **A secret that still holds Terraform's public placeholder is read as not set.**

## What a leaked secret, or a stolen Telegram account, can do

- **The gateway secret** is the one new trust point: the Serverless sandbox has no documented secret store and no signature on what it relays, so the secret *is* the proof that an update came from Telegram. Whoever holds it can post an update as **any linked Telegram id** and act as that person **at their chosen access**: read only for nearly everyone (look things up), Read and act for those who chose it (the confirmation tap is a `Pending` the attacker can also create and press). Limits: the rate limit per account, the audit entry on every change (`via` Telegram), the person told in their chat when access changes. **Remedy: replace it at once, with no overlap** (a new secret in `TELEGRAM_GATEWAY_SECRET`, `_PREVIOUS` left blank, the new one in the bot's `kv`) or switch the bot off (`TELEGRAM_ENABLED=false`). A planned rotation keeps the old one in `_PREVIOUS` until the bot has the new one, then clears it.
- **The bot token** lets someone send messages as the bot, **and**, with the Bot API in general, point the bot's webhook at a server of their own, which would show them what people write to the bot (commands, search words, button data; not the site's replies). Whether Telegram Serverless defends against that is not documented. Revoke the token in @BotFather, replace the secret, and check `npx tgcloud webhook` (`telegram-bot/README.md`). Until the new token is in, the outbox keeps messages for about an hour (a `401` is a setup problem, not the message's fault).
- **A stolen or hijacked Telegram account** is read only until its owner switched on Read and act; then it is that person's role. The owner can unlink from the site, and an administrator can unlink anyone.
- **A person tricked into reading out a code.** The site shows which Telegram account a code belongs to before linking, and the bot tells the chat who it was linked to, with `/unlink`.

## Testing

`apps/telegram/tests/`: `test_linking.py` (the rules, through the service), `test_api.py` (the Profile endpoints, and a test with real transactions that a rejected code keeps its count), `test_oidc.py` (Telegram login against stubbed endpoints, including tokens signed by someone else, `none`, an HMAC with the public key, wrong audience, issuer, nonce, expiry), `test_gateway.py` (authentication, body bounds, what is ignored, repeats, limits, strangers, the handshake), `test_bot.py` (every command, confirmations, the read-only wall, staff steps, returns, both guided requests, unlinking), `test_principal.py` (the same permissions as an access key, the audit label), `test_notify.py` (who gets a copy, what it says and leaves out, buttons, the worker), `test_outbox.py` (delivery, refusals, the token never leaking), `test_settings.py`, and `test_concurrency.py` (threads with their own connections: one confirmation pressed four times creates one loan, an update delivered four times is handled once; a read-then-write claim creates four loans, checked by mutation). The MCP fixtures (`make_item`, `make_loan`, `make_entry`, `nobody`) are imported by `tests/conftest.py`; `Gateway` there posts updates as the relay does. **Checked by mutation** (21 deliberate breaks such as an open gateway, groups served, a confirmation not bound to its chat or never expiring, read only allowed to act, no de-duplication, uncounted wrong guesses, Purpose on the whitelist, an unlimited help text, the token in an error, no OIDC state check, HS256 accepted, read only holding everything: each fails the suite; the one that survived, dropping the explicit "Telegram account already linked" check, is caught by the database's unique constraint with the same answer). **No test reaches Telegram**, and none runs the relay.

**Trying it by hand** (development): set `TELEGRAM_ENABLED=true`, a `TELEGRAM_BOT_USERNAME` such as `TestBot` and a `TELEGRAM_GATEWAY_SECRET` of 32 or more characters in `.env`, recreate `api` (`docker compose up -d`), link the dev admin's Telegram with a code (Profile, or `docker compose exec -T api python manage.py shell -c "..."` calling `linking.start_bot_link`), then post updates like the relay does:

```sh
curl -s http://127.0.0.1:8000/api/telegram/gateway -H "Authorization: Bearer $SECRET" -H "Content-Type: application/json" \
  -d '{"update_id":1,"message":{"message_id":1,"text":"/help","from":{"id":111,"username":"me"},"chat":{"id":111,"type":"private"}}}'
```

## Gotchas

- **Raise after the commit.** A refusal that has to leave something behind (a count, a burned code) must be raised after the transaction that recorded it, and answered, not propagated, by the view (above).
- **`select_for_update` with a nullable join.** `LinkChallenge.user` is nullable, so lock with `select_for_update(of=("self",))` or PostgreSQL refuses the outer join.
- **Callback data is at most 64 bytes** (`render.btn` raises on a longer one: a bug, not input). Pagination, confirmations and form answers are short codes (`p:l:2:all`, `ok:123`, `w:q:2`).
- **A repeated `update_id` is dropped.** Tests that send the same message twice must give each its own `update_id` (`Gateway` counts them).
- **Typography is deliberate** (`×`, `·`, emoji in chat text), so `apps/telegram/**` ignores ruff's RUF001.
- **The relay never sees a person's rights.** It forwards ids and text; everything that looks like authority in a button is re-checked here. Keep it that way when adding a command: add it to `COMMANDS`, call a tool through `principal.call`, and never trust data that came back in a button.
