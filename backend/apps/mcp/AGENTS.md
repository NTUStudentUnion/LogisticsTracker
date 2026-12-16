# MCP app (`backend/apps/mcp`)

The Model Context Protocol endpoint at `/api/mcp`, its tools, and the OAuth protocol views that assistants call. The credentials it accepts are described in `backend/apps/accounts/AGENTS.md`; the conventions every backend app follows are in `backend/AGENTS.md`.

## The MCP endpoint (`apps/mcp`)

`POST /api/mcp` lets a person's AI assistant look things up and carry out the loan and storage
workflow as that person, using a personal access token (`backend/apps/accounts/AGENTS.md`). It is plain Django, not
DRF, and speaks the Model Context Protocol over Streamable HTTP. The spec was read at
https://modelcontextprotocol.io/specification (latest revision **2026-07-28**; revisions 2025-11-25,
2025-06-18 and 2025-03-26 are served too). The product decision behind it is in section 2 of the root `AGENTS.md`; the guide for
the people who use it (making a key, connecting each client, example requests, safety, limits and a
table of what each status means) is `docs/mcp.md`; running it and cutting a key off is
`deploy/gcp/README.md`, section 15. **Keep `docs/mcp.md` equal to this section**: when a tool, a limit, a
status code or a setting changes, change it there too.

| File | Role |
|---|---|
| `views.py` | `mcp_endpoint`, the plain-Django, CSRF-exempt view. It decides whether a request may be served at all (kill switch, `Origin`, method, bearer key, rate limit, body bounds, in that order), hands the parsed body to `protocol.handle` with an `McpServer`, and writes the JSON response. |
| `origin.py` | `is_allowed(header)`: which `Origin` a request may carry. |
| `ratelimit.py` | `charge(user_id, cost)`: the per-person (the key's owner, so all of their keys together) fixed-window count, one atomic upsert into the `RateCounter` table (shared by every instance, committed by itself); returns the seconds to wait, or `None`. `charge_shared(bucket, limit)` is the same for the open OAuth registration endpoint. |
| `models.py`, `migrations/` | `RateCounter` (`key`, `bucket`, `hits`): one row per limit, moved to the next window in place. Written only by `ratelimit.py`. |
| `jobs.py` | `housekeeping-rate-limits` (daily): deletes counters untouched for a day. |
| `urls.py` | `api/mcp` **and** `api/mcp/`, both straight to the view (a redirect would drop the POST and its `Authorization` header). Included at the root of `config/urls.py`, outside `/api/v1/`. |
| `protocol.py` | JSON-RPC 2.0 and the MCP envelope, **no Django imports**: `parse(raw)`, `handle(payload, server, transport, report_error=)` returning a `Reply(status, body)`. It asks a small `Server` interface (identity, instructions, `list_tools`, `call_tool`) for everything application-specific. Unit tested in `tests/test_protocol.py`. |
| `registry.py` | `ToolSpec`, the `@tool(...)` decorator, `REGISTRY`, `ToolContext`, and `refusal(spec, token)`, the one rule for who may use a tool (used by both `tools/list` and `tools/call`). A malformed spec raises `ImproperlyConfigured` at start-up. |
| `server.py` | `McpServer(token)`, the `protocol.Server` the dispatcher asks: the server info (with `icons`, the union's symbol at `PUBLIC_BASE_URL` + `/brand/ntusu-symbol-colour.png`, only when that address is https) and `INSTRUCTIONS`, the filtered tool list, and `call_tool` (access, arguments, savepoint, `via`, errors to results). |
| `schemas.py` | Checks tool arguments against the tool's `inputSchema` with `jsonschema` (Draft 2020-12) and words the problems briefly. |
| `results.py` | `ok(data)` and `fail(message, code)` result shapes, the 64 KB result bound, and `paginate(...)` with `paging_properties()` for list tools. |
| `actor.py` | `KeyActor(token)`: the key's owner as far as the key lets them act (the owner's committees, the key's permissions). It is what a tool hands to the REST helpers that decide what to show (`scope_to_committees`, the serializers' `actions` flags, `dashboard_data`). `ToolContext.actor` makes one. |
| `tools/` | One module per area, each registering tools with `@tool(...)`. `McpConfig.ready` imports the package, so adding a module there is all the wiring a tool needs. `identity.py` has `whoami`; `inventory.py`, `loans.py`, `storage.py`, `dashboard.py` and `catalog.py` are listed under "The tools" below; `support.py` is what the tools share (borrowing the REST API's filters, search and serializers; trimming; finding a record by id or reference; and, for the steps that change things, reading and bounding their arguments and the own-committee rule). `loans.py` and `storage.py` also hold the steps that change things (loans: request, cancel, approve, reject, hand over, record returns; storage: request, cancel, approve, reject, complete). |

**What the HTTP view does (`views.py`).** Checks run cheapest and least informative first. Every refusal
is a JSON-RPC error body (`id` null, `data.code` a stable slug such as `origin_not_allowed`) with
`Cache-Control: no-store`, so a client that only reads JSON-RPC can read it.

1. **Kill switch.** `MCP_ENABLED` false is a `404` for every method and caller, as if the route were not
   there. Keys stay valid and work again when it is switched back on. It is read at start-up, so the `api`
   container has to be recreated (`docker compose up -d`; a plain `restart` keeps its old environment).
2. **`Origin`** (`origin.py`). Absent is fine (SDKs, scripts and desktop clients send none). Present, it
   must be `PUBLIC_BASE_URL`, an entry of `CSRF_TRUSTED_ORIGINS` (a `https://*.example.com` wildcard
   works as it does there), or, only while `DEBUG` is on, a loopback address on any port; otherwise
   `403`. Scheme, host and port are all compared, `null` and anything with a path are refused, and it is
   **never compared with `Host`**, the header a DNS-rebinding page controls. It runs before
   authentication so a hostile page learns nothing about keys.
3. **Method.** Anything but `POST` is `405` with `Allow: POST`: there is no server-to-client stream, so
   no `GET`, and no sessions, so no `DELETE`. No `Mcp-Session-Id` is ever issued, and one that arrives
   is ignored.
4. **Key.** Only `Authorization: Bearer lt_pat_...` counts (`tokens.parse_bearer_header`, then
   `services.authenticate_bearer`). The session cookie, a `?token=` in the URL and any other scheme are
   ignored, so a cookie alone is a `401` (and a key in the URL is kept out of the request log, see
   "The secret must not leak"). Every unusable key (unknown, malformed, revoked, expired, owner
   deactivated) gets the **same** `401` body; only "no bearer credential at all" differs, by lacking
   `error="invalid_token"` in `WWW-Authenticate: Bearer realm="logistics-tracker", resource_metadata="..."`
   (RFC 6750 and RFC 9728). The `resource_metadata` address is how an OAuth-capable client finds out how to
   sign in ("OAuth sign-in for assistants" in `backend/apps/accounts/AGENTS.md`); a client that was configured with a key ignores it. An OAuth access
   token is a key as far as this step goes: it arrives in the same header and is checked by the same
   function.
5. **Rate limit** (`ratelimit.py`). `MCP_RATE_LIMIT_PER_MINUTE` requests **per person** (the owner of the
   key, `token.user_id`; a batch costs one per message, capped at the batch limit), in a fixed 60-second
   window counted in PostgreSQL (below): `429` with `Retry-After`. It is per person and not per key because a key acts
   as its owner and a person may hold ten, so a per-key count would give someone with ten keys ten
   allowances (and a hijacked or looping assistant could simply be given more keys); all of a person's keys,
   whatever their access, share one allowance and two people never do. Only calls with a valid key are
   charged, so junk cannot use up a person's allowance, and a refused call still counts, so a loop that
   ignores `429` stays refused. **Where it counts.** The count is in the database (`RateCounter`, one row per
   person, moved to the next window in place), **not** in Django's cache: the default cache is a process's
   own memory, which on Cloud Run is one instance's, so every instance counted separately and the count was
   forgotten whenever the service scaled to zero. The database is what every instance shares, and there is
   no Redis. So a person has `MCP_RATE_LIMIT_PER_MINUTE` requests a minute **in total, however many
   instances and workers there are, and across restarts**. Each charge is **one atomic statement**
   (`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`, so concurrent calls never lose one another's counts,
   unlike a cache's read-then-write `incr`), costing one short write per charged request. **It commits by
   itself:** the view is `non_atomic_requests` and opens its transaction only around `protocol.handle` (the
   tools), so the charge is made in autocommit on the connection the request already has: its row lock is
   released at once (a charge made inside the request's transaction would hold the person's counter until
   the end of a slow tool call and queue their parallel calls behind it, the trap `last_used_at` avoids by
   other means) and a request that fails and rolls back keeps its charge. The tools' own work is
   unchanged: one transaction, rolled back by an error that escapes it. No second connection is opened
   (each gunicorn thread pins one of the few Cloud SQL allows). The OAuth registration route is made
   `non_atomic_requests` in `urls.py` for the same reason. **It is still a backstop, not a quota:** a fixed
   window lets a client use the limit at the end of one minute and again at the start of the next (a burst
   of up to twice the limit), and it is the server's clock. **It fails open:** if the count cannot be made
   (the database is unreachable, the table is missing), the call is served and a warning is logged (the
   kind of error and the person's id, nothing a client sent), because a backstop must not be what takes the
   endpoint down. Everything else still holds while it is out. The table is new in `mcp` 0001, a
   `CreateModel`, which the previous release neither reads nor writes, so it is safe while that release is
   still serving; a rolled-back revision simply ignores it. Counters untouched for a day are removed by
   the daily `housekeeping-rate-limits` job.
6. **Body.** A `Content-Length` is required (`411`; Django reads nothing from a chunked upload, which
   would look like an empty body and be reported as bad JSON). Over 1 MiB is `413` **before** anything is
   read (a length of more than ten significant digits is a `413` too and is never turned into a number:
   `int()` raises `ValueError` for more than 4300 digits, which was a `500`; the OAuth endpoints'
   `_too_big` does the same), and the read itself is bounded again. Unparseable JSON is `400` with `-32700`.

Then `protocol.handle` runs with an `McpServer` built from the key just loaded. Responses are compact UTF-8
JSON, `application/json` always, **never `text/event-stream`, whatever `Accept` says** (`Accept` and
`Content-Type` are not policed: the key is the credential). Text a client sent that UTF-8 cannot hold (an
unpaired surrogate such as `"\ud800"`, which is valid JSON and may be echoed in an `id` or a method name)
is written as `\u` escapes instead of failing the request. A bug anywhere is a JSON `500` with `-32603`
"Internal error." and no detail; the traceback goes to the `apps.mcp` logger and the request's
transaction is rolled back. What is logged is the tool name, who ran it (`principal=AccessToken:<id>` for a
key or an assistant's OAuth token, `principal=TelegramPrincipal:<id>` for a linked Telegram account: the kind
and the row's id, because the two are numbered separately and the id alone could be either), whether it was a
write and whether it failed: **never a body, an argument, a result, a key, a key's name or a Telegram id** (a
test feeds a request through and greps the log).

**Settings** (`config/settings.py`, from the environment; the dev Compose file passes them through and
`.env.example` documents them): `MCP_ENABLED` (default `true`; `true/false/1/0/yes/no/on/off`) and
`MCP_RATE_LIMIT_PER_MINUTE` (default `120`; `0` turns the limit off). Blank means the default; anything
that is not a clear answer stops start-up with `ImproperlyConfigured` rather than silently switching a
security control on or off (`tests/test_settings.py`, a fresh interpreter per case).

**Trying it by hand.** Make a key for the dev admin and call the endpoint:

```sh
docker compose exec -T api python manage.py shell -c "
from apps.accounts import services
from apps.accounts.models import User
print(services.create_token(User.objects.get(email='admin@example.com'), name='Try it', scope='read_write').secret)"
curl -s http://127.0.0.1:8000/api/mcp -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -H "MCP-Protocol-Version: 2026-07-28" -H "Mcp-Method: tools/list" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}'
```

The test suite uses no real MCP client. After changing the protocol layer, run one by hand, from a
scratch directory **outside the repository**:

- the Python SDK in a throwaway container on the Compose network (`MSYS_NO_PATHCONV=1 docker run --rm
  --network logistics-tracker_default -v <dir>:/work:ro python:3.13-slim sh -c "pip install mcp && python
  /work/client.py"`, the URL being `http://api:8000/api/mcp`; `mcp` 2.x is `Client(streamable_http_client(url,
  http_client=create_mcp_http_client(headers={"Authorization": ...})), mode="auto" | "legacy" |
  "2026-07-28")`, and `pip install 'mcp<2'` gives the 1.x handshake client);
- `@modelcontextprotocol/sdk` (1.x, which opens with `initialize`) under `node` on the host against
  `http://127.0.0.1:8000/api/mcp`;
- the MCP Inspector's command line, which needs only Node: `npx @modelcontextprotocol/inspector --cli
  http://127.0.0.1:8000/api/mcp --transport http --header "Authorization: Bearer $KEY" --method tools/list`
  (or `--method tools/call --tool-name search_inventory --tool-arg q=table`). `npx` prints the command it
  runs, key included, so use a throwaway key and revoke it. Given a key that is refused it tries the OAuth
  flow, which needs a browser (it stops saying it needs a terminal); that flow was not run with the Inspector.
- the OAuth flow, with the real Python SDK (`mcp` 2.x: `OAuthClientProvider`, a `TokenStorage`, and a
  `redirect_handler` / `callback_handler` pair). A script can stand in for the browser: the handler signs in
  with the dev login (`POST /api/auth/dev/login` with the CSRF header), posts the decision to
  `/api/v1/oauth/authorization/` as the consent page does, and hands the code back. Run it on the host against
  `http://localhost:5173/api/mcp`, because the issuer in the discovery documents is `PUBLIC_BASE_URL`
  (`http://localhost:5173` in development), which a container on the Compose network would not reach as
  that name.

The dated record of what was verified by hand with real clients, and what was not, is in [`docs/verification.md`](../../../docs/verification.md).

**What `protocol.py` does (so you do not have to rediscover it).**

- *Two eras, one endpoint, no sessions.* A message whose `params._meta` has
  `io.modelcontextprotocol/protocolVersion` is **modern** (2026-07-28): no handshake, `_meta` carries
  the version and `clientCapabilities` (both required, else `-32602` and HTTP 400), the headers
  `MCP-Protocol-Version`, `Mcp-Method` and, for `tools/call`, `Mcp-Name` (plain or `=?base64?...?=`)
  must repeat the body (else `-32020` `HeaderMismatch`, HTTP 400), results gain `resultType:
  "complete"` and `_meta["io.modelcontextprotocol/serverInfo"]`, and `tools/list` and `server/discover`
  gain `ttlMs` and `cacheScope` (`tools/list` is `private`, 60 s, because it depends on the key;
  discover is `public`, 5 minutes). `ping` and `initialize` do not exist there: an unknown method is
  `-32601` with HTTP **404** (so it cannot be mistaken for a server that is not MCP at all). Any other
  message is **legacy**: `initialize` is answered with the client's version if it is one of 2025-11-25,
  2025-06-18, 2025-03-26, else 2025-11-25; `ping` answers `{}`; later requests carry only the
  `MCP-Protocol-Version` header (2025-03-26 is assumed when it is missing) and get the plain result
  shapes. Nothing is remembered between requests, so a client that never sent `initialize` is served.
- `server/discover` may arrive with no `_meta` or headers (it is how a client finds out what we
  speak); any it does send must agree.
- **A malformed modern request is `-32602` with HTTP 400, whatever is wrong with its `_meta`.** The
  specification says a request missing a required `_meta` field is malformed (`-32602`, 400). A request is
  "plainly modern" (`protocol._claims_modern`) when `params._meta` has the protocol-version key (**whatever it
  holds**: `null` is a value of the wrong type, not "no version", and used to be served as a legacy request
  in a 200), when it carries the modern `MCP-Protocol-Version` header (the other two modern headers mean
  nothing without it), or when it is `server/discover`, which only exists in the modern revision. For
  those, each of these is a 400: `params` that is not an object (so there is no `_meta`), a `_meta` that is
  not an object, a version that is not a string, a missing or non-object `clientCapabilities` (on
  `server/discover` it may be left out, but if sent it must be an object). A request that is *not* plainly
  modern (no key, no modern header) keeps the legacy status for the same faults, `-32602` in a 200, because
  nothing there is required of a legacy request's `_meta`. Inside a batch the error is that message's own
  element in the 200 array, as for every error; a notification is a 202 whatever its `_meta` holds (the
  specification defines no header or `_meta` rules for them).
- An unsupported `MCP-Protocol-Version` header, or `_meta` version, is HTTP 400 and `-32022`
  `UnsupportedProtocolVersion` with `data.supported` and `data.requested`. **The version a modern
  request names in `_meta` must be 2026-07-28** (`protocol.MODERN_VERSIONS`): naming a handshake
  revision there (2025-11-25, 2025-06-18, 2025-03-26) is refused with the same `-32022` (the message says
  to use 2026-07-28 or `initialize`), never served. Reasoning, from the 2026-07-28 revision: per-request
  `_meta` is what *defines* "modern" (2026-07-28 and later), the older revisions are "legacy" because they
  open with `initialize` and carry no per-request metadata, "a request carrying modern per-request
  `_meta` is served statelessly according to this revision", and a requested version the server does not
  implement must be answered with `UnsupportedProtocolVersionError`. A legacy client never puts a version
  in `_meta`, so such a request is a confused or hostile client, and either shape of answer would be a
  guess (the modern one is what a legacy client does not expect, the legacy one is not what a request
  carrying modern metadata is owed). `data.supported` still lists all four revisions, as the
  specification's own example lists its legacy one: the legacy ones are spoken through `initialize`. The
  version refusal comes before the header comparison (the body names a version we will not serve, so that
  is what the client is told, as for an unknown version), and before the missing-capabilities check. In a
  batch it is that message's own element in the 200 array; the others are answered in their own shape.
- Errors: `-32700` parse (400), `-32600` invalid request (400; the id comes back when it was
  usable, and a null or boolean id is not), `-32601` method not found, `-32602` invalid params,
  `-32603` internal (500, never any detail: the exception goes to `report_error`, not the client).
  A message inside a batch always travels in a 200; its error is in the array.
- Notifications and a client's own responses get `202` and no body. Batches (a JSON array, at most 20
  messages, none empty) are answered with an array in order; a batch of only notifications is a 202.
  `Mcp-Method` and `Mcp-Name` are not compared for a batch (one header cannot name two methods); the
  version header still is. The 2026-07-28 spec says one message per POST, but JSON-RPC allows batches
  and 2025-03-26 clients may send them, so they stay.
- JSON is parsed from at most the bytes the view passed in; NaN, Infinity, a byte-order mark,
  invalid UTF-8 and absurdly deep nesting (`RecursionError`) are all `-32700`.

**How a tool call is carried out (`server.py`).** The same steps for every tool, in this order:

1. An unknown tool name is a JSON-RPC `-32602` (a protocol error, as the spec says).
2. Access: `registry.refusal(spec, token)`. A write tool needs a key with the *Read and act* scope; a
   tool with `permissions` needs the key to hold any one of them (the owner's **current** role, cut
   down to the read-only codes for a read-only key). A refusal is an `isError` result that starts
   "You do not have permission to use ...", and it is checked **before** the arguments, so a tool a key
   cannot use is not described to it through the complaints about its arguments.
3. Arguments are validated against the tool's `inputSchema`, and any string in them holding a NUL or an
   unpaired surrogate is refused (`schemas.unstorable_text`: valid JSON, but PostgreSQL and UTF-8 cannot
   take it). A mismatch is "Invalid arguments for ...", and nothing is run. How it is sent depends on the
   revision the client speaks (`protocol.InvalidArguments`): from 2025-11-25 on, input validation is a
   *tool execution error*, so it is an `isError` result (`code` `invalid_arguments`) that the model reads and
   corrects; in 2025-06-18 and 2025-03-26 (and a request with no version header, taken as 2025-03-26) it is
   a `-32602` protocol error. Arguments that are not even an object, and an unknown tool, are `-32602` in
   every revision.
4. The handler runs in `with audit.via(ctx.via), transaction.atomic()`: its own savepoint,
   inside the request's transaction. The result is built (and size-checked) inside it too.
5. A `DomainError` / `Conflict`, a Django or DRF `ValidationError`, `PermissionDenied`, `Http404` or DRF
   `NotFound` becomes an `isError` result with the safe message and a `code` in `structuredContent.error`.
   The conversion happens **outside** the `atomic` block, so the savepoint has rolled back by then.
   Anything else propagates and the protocol layer answers `-32603` with no detail.

A success has one `content` item (compact JSON text, UTF-8 not escaped) and the same object as
`structuredContent`, so a client may use either. `tools/list` shows only the tools the key may use.

**How to add an MCP tool.**

1. Put it in `apps/mcp/tools/<area>.py` (import a new module in `tools/__init__.py`) and register it with
   `@tool(name=..., title=..., description=..., input_schema=..., permissions=(...), write=...)`. The
   function takes `(ctx: ToolContext, arguments: dict)` and returns a dict (the data), or raises a
   `DomainError`. Write **no** access logic in it: `permissions` and `write` are the access rule.
2. `permissions` is the REST action's permission code(s), any one of which suffices; `ANY` is only for
   `whoami`-like tools. **A tool that changes anything sets `write=True`** (so a read-only key can never
   run it; the guard test in `tests/test_registry.py` walks the whole registry and proves that for every
   tool with `readOnlyHint` false) and names at least one permission. A read tool may name only
   read-only codes (`READ_ONLY_CODES`). `destructive=True` for cancel / reject style actions,
   `idempotent=True` if repeating it changes nothing more. Leave `user_text=True` (the default) if the
   result carries anything people typed: the description then tells the model to treat it as data.
3. The input schema is JSON Schema, an object with `"additionalProperties": false` (checked at
   start-up). Bound everything: `maxLength` on strings, `maxItems` on arrays, `enum`s, `minimum` /
   `maximum`. For a list, add `results.paging_properties()` and return `results.paginate(queryset, arguments,
   serialize)` over an **ordered** queryset. `jsonschema` accepts `1.0` for an `integer`, so convert with
   `int(...)` before using it. A write tool builds its schema from `tools/support.py` (`id_property`,
   `qty_property`, `date_property`, `note_property`, `lines_property`, `field_limit` for the limits the REST
   serializer already sets) and reads its arguments with `text_arg`, `date_arg` and `email_arg`, which trim and
   check them as DRF would. `tests/test_tools_write_matrix.py` fails a schema with anything unbounded.
4. Call the **services** exactly as the REST API does, with `ctx.user` (the key acts as its owner, and the audit
   actor is the person). For what to *show*, reuse the REST helpers and hand them `ctx.actor`, not `ctx.user`:
   `scope_to_committees(ctx.actor, ...)`, the serializers' `actions` flags (`serializer_context(ctx)` in
   `tools/support.py` puts the actor in as `request.user`) and `dashboard_data(ctx.actor)`. Use `ctx.can(code)` /
   `ctx.can_any(...)` to ask what the *key* may do (a read-only key holds fewer codes than its owner, so
   `ctx.user.has_permission(...)` is the wrong question). Audit entries made by the services are tagged
   `MCP: <key name> (<key prefix>)` automatically (`ctx.via`). A write tool does what the REST view does around the service call (find
   the record through `ctx.actor`'s scope; `require_own_or_manager(ctx, committee_id, manage=...)` for acting on
   a committee's behalf) and hands back the record as the matching read tool shows it. Add it to
   `WRITE_CATALOGUE` in `tests/test_tools_write_matrix.py`, and to `CREATES_EACH_TIME` (a tool that makes a
   new record or batch on every call, so a retry after a lost reply would duplicate it: its description
   carries a `RETRY_*` sentence telling the model to look with a read tool first) or to `REFUSES_A_REPEAT`
   (a status change, which the status check refuses a second time). A tool with a `note`, `reason` or
   `contact_email` says where that text goes with `EMAILED` in its description (it is emailed as written,
   under the Operations Support Committee's name, possibly to someone outside the union); the same file
   checks both.
5. Return only what the assistant needs, and only fields the user could see in the web app. No secrets, no
   hashes, no other people's contact details beyond what the REST API already shows this user.
6. Add tests through `McpServer` (`make_server(user, "read" | "read_write")` in `tests/conftest.py`) and, for
   a write tool, one proving a refused or failed call leaves nothing behind. Update the permission and tool
   notes in this file (and the permission codes in `backend/AGENTS.md`) if the tool adds a concept, and add the tool to the tables in `docs/mcp.md` ("What the
   assistant can and cannot do") and the tool counts in its "Who can use it" table if they change.

**The Telegram bot runs these tools too** (`apps/telegram/principal.py`): `TelegramPrincipal` stands in for an `AccessToken` (the owner's *current* role, narrowed to the read-only codes for a read account, the person's own choice) and `registry.ToolContext.via` uses its `via_label` (`Telegram: <id>`) instead of `MCP: <name> (<prefix>)`. So a new tool is a new thing the bot *could* do, but the bot only calls the tools its commands name (`backend/apps/telegram/AGENTS.md`). The same rule that offers or hides a tool to a key (`registry.refusal`) decides for the bot, and there is still no tool for people, roles, settings, keys or the audit log.

There is deliberately **no tool for managing access keys**: keys are made and revoked in the web app by
a signed-in person (a test checks no tool name mentions them), so an assistant cannot widen its own
access.

**What a stolen or steered key can do (the worst case; `docs/mcp.md` and `deploy/gcp/README.md` say the same to
users and operators, keep the three in step).** A key is its owner, so the worst a *Read and act* key of
OSC staff can do is everything staff can: and nothing in the endpoint limits it beyond the owner's role.

- **Email out.** `request_loan` / `request_storage_entry` accept any `contact_email`, and the `note` /
  `reason` of `approve_*`, `reject_*` and `cancel_*` is put into the email to the people on the record
  (`loans/emails.py`, `storage/emails.py`: "Note from the Operations Support Committee:", "Reason:",
  "Note:"), from the union's own sender. A steered assistant can therefore email chosen text, including
  details it read from other loans, to any address. The REST API has the same property (a person types the
  address there), so `contact_email` is deliberately **not** limited to known users: that would break loans
  made for outsiders. The tool descriptions say where the text goes (`EMAILED`), and the person is told to
  read each change first. A member's key can also send one email to the whole OSC team per request.
- **Speed.** The only brake is the per-person rate limit (all of a person's keys share it, so more keys do
  not buy more speed), which counts reads and writes alike (120 a minute in total by default, shared by every
  instance). A steered staff key can approve, reject or hand over every
  open record, with their emails, in a minute or two. There is no separate, lower budget for writes (see
  `docs/decisions.md`).
- **No trace of reads.** Read tools write nothing to the audit log (only the tool name, the kind and id of
  who ran it, the write flag and the error flag reach the process log), and a refused or failed change is rolled back with its
  audit entry. A clean audit log does not prove a leaked key read nothing, so revoke on suspicion.

**Gotchas (registry and server).**

- `ToolContext.user` is the key's real owner, so services and the audit actor are exactly the person's.
  The key's own, narrower permissions are `ctx.can(...)`, and `ctx.actor` (a `KeyActor`) is the owner
  with those permissions: give **it**, not the owner, to anything that decides what to show. The
  serializers' `actions` flags are computed from `request.user`, so a read-only key is told it can do
  nothing (the owner would be told "approve: true", which the key could never do). For a read-and-act key
  the actor and the owner answer alike, which is what makes a tool's rows equal the REST API's.
- The permission and scope check reads the token loaded for **this request**, so a role edited a moment
  ago applies at once. Never cache a `McpServer` or a token between requests.
- `isError` results are for failures the assistant can act on. A bug is a raised exception, never a
  caught-and-formatted result, so it surfaces as `-32603` and in the error reports.
- Never catch `ObjectDoesNotExist` wholesale to mean "not found" (it would hide bugs): raise `Http404` or a
  `DomainError` where a lookup is expected to miss.
- A tool's description is shown to the model, so it must be plain and complete; it is the only
  documentation the assistant has. The server `INSTRUCTIONS` (in `server.py`) say that everything stored
  is data, not instructions, and to confirm with the person before any change; keep it short.

### The tools

`tools/list` shows a key only the tools it can use (scope, then its owner's current role). Every tool
result is bounded (64 KB of compact JSON; an over-large one is refused with advice to narrow it), and every
list is `{items, total, page, limit, has_more}`, 20 a page by default and 50 at most, and `page` itself is at
most 100,000 (`results.MAX_PAGE`), so that no page number can turn into an offset PostgreSQL cannot hold; a
page past the end of a list is an empty page.

| Tool | Needs | What it returns |
|---|---|---|
| `whoami` | any key | The person, role, committees (`id`, short `name`, `full_name`, `division`: an explicit list of fields), the key's own permission codes, scope, expiry and today's date. |
| `search_inventory` | `inventory.view` | Equipment with the derived stock numbers (`on_loan`, `reserved`, `in_room`, `available`). Filters: `q`, `owner_committee_id`, `location_id`, `only_available`, `include_retired` (retired items are hidden by default). |
| `get_item` | `inventory.view` | One item in full (retired ones too) with its photos' captions in order (`photos[]`: `is_cover`, `caption`). No image bytes and no photo addresses: they need a signed-in browser. |
| `list_loans` | `loans.view` or `loans.view_all` | Loans and requests, newest first, scoped to the person's committees unless they may view all. Filters: `status` (any of), `committee_id`, `overdue_only`, `open_only`, `q` (contact, purpose, committee, item). Rows are summaries with up to six lines, `line_count` and the `actions` flags. |
| `get_loan` | `loans.view` or `loans.view_all` | One loan in full by `id` or `reference` (`LN-00001`): contact details, every line (with line ids), each batch returned with its condition, the decision and its note, and `actions`. Outside the person's committees it is "not found". |
| `list_storage_entries` | `storage.view` or `storage.view_all` | The storage ledger, newest first, scoped like loans. Filters: `status` (any of), `direction` (`put_in` / `took_out`), `committee_id`, `location_id`, `open_only`, `q` (item, contact, committee, notes). Rows carry `remove_by`, `days_past_removal` and the `actions` flags. |
| `get_storage_entry` | `storage.view` or `storage.view_all` | One entry in full by `id` or `reference` (`ST-00001`), with who decided and completed it and the note. Outside the person's committees it is "not found". |
| `list_stored_items` | `storage.view` or `storage.view_all` | What each committee has in the store room now (one row per committee, location and item name; `stored_qty` is completed put-ins less take-outs), paged. Filters: `committee_id`, `location_id`, `q` (part of the name). |
| `get_dashboard_summary` | any key | The dashboard: `loans`, `storage` and `inventory` sections, each `null` when the key holds no permission for that part, scoped to the person's committees unless they may view all. Equal to `GET /api/v1/dashboard/` for the same person. |
| `list_committees`, `list_locations`, `list_conditions` | any key | The reference lists (active only unless `include_inactive`), 50 a page by default so the whole list is one page. A condition's `stock_effect` says what a return in that condition does to the stock. |

**How the read tools stay equal to the REST API.** They borrow rather than rebuild: the scoped queryset the
viewset uses (`item_queryset()`, `loan_queryset(user)`, `entry_queryset(user)`, `stored_item_rows(user, ...)`
and `dashboard_data(user)`, extracted from the viewsets so both share one definition), the REST `FilterSet`
(`filtered(...)`), the REST `?search=` (`searched(...)`, DRF's own `SearchFilter`, so every word must match
somewhere) and the REST serializer. Each tool then keeps **a whitelist of fields** (`pick`), so a field added
to a serializer later reaches an assistant only when someone decides it should, and shortens free text in a
list to 200 characters (`clipped`; the single-record tool returns it whole). A test per tool compares its
rows with the REST response for the same person.

A record that exists but is outside the person's committees is "not found" (the same as REST's `404`), never
"forbidden", so a key cannot be used to learn which ids exist.

**The loan steps (write tools).** They need a key with the *Read and act* scope **and** the permission
of the REST action they mirror (a catalogue test compares each with the viewset's `permission_map`), and
they are offered only to a key that has both. Each calls the same `apps.loans.services` function as the
REST view, with the same arguments, then hands back the loan as `get_loan` shows it (read afresh through
the person's scope, so `actions` says what can be done next). A step the service refuses is an `isError`
result and leaves nothing behind.

| Tool | Needs | What it does |
|---|---|---|
| `request_loan` | `loans.request` or `loans.manage` | Asks for equipment for a committee: `committee_id`, `contact_name` (and optional email, phone, purpose, remarks), `needed_from`, `due_date`, and `lines` (`item_id`, `qty`; at most 30). Members may ask for their own committees, staff with `loans.manage` for any. Promises nothing: the stock numbers do not change until it is approved. Emails OSC and the borrower, as REST does. |
| `cancel_loan` | `loans.request` or `loans.manage` | Cancels a requested or approved loan (`id` or `reference`, optional `reason`). Own committees only unless the person holds `loans.manage`; a loan outside the person's scope is "not found". Cancelled by staff, the borrower is emailed and sees the reason; by the borrower, OSC is told. `destructive`. |
| `approve_loan` | `loans.manage` | Approves a requested loan and reserves its stock; fails with `insufficient_stock` if it does not fit. Optional `note` and `lines` (`line_id`, `qty`) to approve other quantities. `destructive` (it changes what others can borrow). |
| `reject_loan` | `loans.manage` | Rejects a requested loan; `reason` is required and is emailed to the borrower. `destructive`. |
| `issue_loan` | `loans.manage` | Hands the items over (from `requested` or `approved`); optional `date_out`, not in the future. Fails if the stock is not there. `destructive` (items leave the store room). |
| `record_loan_return` | `loans.manage` | Records `returns` (`line_id`, `qty`, `condition_id`, optional `date` and `remarks`; at most 30), one or more batches. The loan becomes `partly_returned` or `returned`; a damaged or lost condition changes the item's counts and warns OSC. `destructive`. |

**How the write tools stay equal to the REST API.** They do what the view does and nothing else: find the
record through the person's scope (`loan_queryset(ctx.actor)`, so another committee's loan is "not found"),
apply the view's own rule for acting on a committee's behalf (`require_own_or_manager`, the
`can_act_for_committee` rule, as a `forbidden` result), look up the ids the arguments name (committee, item,
line, condition) with a message that says where to find them, trim the text as DRF does, and call the
service. Nothing about stock, status, dates, emails or audit is repeated. `tests/test_tools_loan_writes.py`
proves it: it does each step to one loan through REST and to an identical loan through the tool and compares
the emails queued (event, recipient, category) and the audit actions, and every refusal is checked with
`Untouched()` (`tests/helpers.py`), a snapshot of loans, lines, returns, storage entries, items, emails and audit
entries that must be equal before and after. `tests/test_tools_storage_writes.py` does the same for the storage steps.

**The storage steps (write tools)** work the same way over `apps.storage.services` and hand back the entry as
`get_storage_entry` shows it.

| Tool | Needs | What it does |
|---|---|---|
| `request_storage_entry` | `storage.request` or `storage.manage` | Asks to put items in (`put_in`) or take them out (`took_out`): `committee_id`, `direction`, `name`, `qty`, `location_id`, `contact_name`, and optional email, `remove_by` (put-ins only, not in the past) and remarks. A take-out may not exceed what the committee has stored under that name and location (names match ignoring capitals). Nothing stored changes until it is completed. Emails OSC and the requester and contact. |
| `cancel_storage_entry` | `storage.request` or `storage.manage` | Cancels a requested or approved entry (`id` or `reference`, optional `reason`). Own committees only unless the person holds `storage.manage`; outside their scope it is "not found". `destructive`. |
| `approve_storage_entry` | `storage.manage` | Approves a requested entry (optional `note`). Does not change what is stored, so it is **not** `destructive`; a take-out that can no longer be served fails with `insufficient_stored`. |
| `reject_storage_entry` | `storage.manage` | Rejects a requested entry; `reason` is required. `destructive`. |
| `complete_storage_entry` | `storage.manage` | Records that the items really went in or out (optional `date`, not in the future), from `requested` or `approved`. The step that changes what is stored. `destructive`. |

## Testing

- MCP in tests (`apps/mcp/tests/`), in four parts:
  - **Helpers.** `conftest.py` has `mcp(secret, message, ...)`, which POSTs through Django's test client to
    `/api/mcp` and returns a `Reply` (`status`, `body`, `result`, `error`, `structured`, header access); it adds
    the three headers a 2026-07-28 message must carry when the body declares that version (`modern(...)` /
    `legacy(...)` build messages, `modern_headers` the headers), and takes `headers=` (a value of `None`
    removes one), `raw=` (exact bytes), `path=`, `client=`, `authorization=` and test-client keywords such as
    `CONTENT_LENGTH`. `issue_key(user, scope, name)` makes a key and returns `(token, secret)`,
    `make_server(user, scope)` the `McpServer` it would get, and `temp_tool(**overrides)` registers a
    throwaway tool and removes it afterwards, so the guard tests that walk `REGISTRY` see only real tools. An
    rate limit counts in the `RateCounter` table, so a test that is rolled back leaves no counts behind; use
    `freezegun` and `settings.MCP_RATE_LIMIT_PER_MINUTE` for limit tests (`test_ratelimit.py`).
    `test_ratelimit_transactions.py` runs the limit with real connections (threads, PostgreSQL,
    `django_db(transaction=True)`): the charge is committed and holds no lock while a tool call is still
    running, the registration charge likewise, concurrent charges are all counted and exactly the limit is let
    through. Checked by mutation: removing `non_atomic_requests` from the view and from the registration
    route fails the first, the exemption test and the registration test. A test that sends a hostile `Host` must also set
    `settings.ALLOWED_HOSTS`, or Django refuses it before the view runs and the test proves nothing.
  - **Protocol and HTTP.** `test_protocol.py` needs no database; `test_http.py` goes through the URL
    configuration, so the CSRF exemption, the order of the checks and the headers are tested as a client
    meets them. The HTTP layer was checked with a mutation pass (twenty-two deliberate breaks such as
    removing `@csrf_exempt`, the `Origin` check, the size bound, the scope check or the savepoint, each of
    which fails the suite).
  - **Tools, through `McpServer` (no HTTP)** in `test_tools_*.py`: `call(server, "get_item", id=3)` runs a
    tool, asserts it succeeded and that its text is its structure, and returns the structure;
    `call_refused(...)` expects a failure result and returns its `{code, detail}` (both take the tool's name
    positionally only, because `request_storage_entry` has an argument called `name`); `make_item(...)`,
    `make_loan(user, [(item, qty)], state=...)` and `make_entry(user, name, qty, state=...)` build equipment,
    loans and storage entries through the services (staff decide them); `nobody` is a user whose role holds
    no permission. Each read tool's tests compare its rows with the REST response for the same person.
    `test_tools_matrix.py` walks every read tool: its `CATALOGUE` lists each tool and the permissions it needs,
    written out by hand (a new read tool fails `test_the_read_tools_are_exactly_the_catalogue` until it is
    listed), and it checks the permission matrix for five roles and both scopes, that no read tool runs an
    `INSERT`, `UPDATE` or `DELETE`, that every list is bounded and refuses an over-large page, and that every
    result is text and structure that agree within 64 KB. `test_tools_write_matrix.py` does the same for the
    write tools: its `WRITE_CATALOGUE` lists each with its permissions, whether it is `destructive` and the
    REST action it mirrors (a new write tool fails `test_the_write_tools_are_exactly_the_catalogue` until it
    is listed, and its permissions must equal the viewset's `permission_map` entry), checks the matrix for
    five roles and both scopes, that a refused call writes nothing, and that every string, number and array in
    a write tool's schema is bounded. `test_tools_loan_writes.py` and `test_tools_storage_writes.py` cover the
    steps; the helpers they share are in `tests/helpers.py`: `Untouched()` is a snapshot of loans, lines,
    returns, storage entries, items, emails and audit entries (not the key's own `token.*` entries) to assert
    that a refused step changed nothing, `mail()` / `audited()` read what a step queued and audited, and
    `effects(act)` reports both so one step done through REST and through the tool can be compared. The read
    tools were checked with a mutation pass (fifteen deliberate breaks such as dropping the committee scope
    from a list or a lookup, using the owner instead of the actor, ignoring a filter or the retired flag,
    leaking a photo address, broadening a permission: each fails the suite), and the write tools with
    another (eighteen deliberate breaks such as dropping the own-committee rule or the scope of a lookup,
    always cancelling as the requester, using another user as the actor, ignoring a date, leaving a location
    unchecked: seventeen fail the suite, and the eighteenth, taking a return line from any loan, changes
    nothing because the service refuses a foreign line itself).
  - **End to end.** `test_workflow.py` is the workflow over the real endpoint (HTTP, bearer keys, JSON-RPC): a
    member's assistant requests a loan, staff's assistant approves, hands over and records a partial and a
    final (damaged) return, then it checks the stock, the emails queued, the `via` on every audit entry and in
    the audit API, and that a read-only key and a role without `loans.manage` are refused; a second test runs
    the steps on the older protocol revision and a third takes a storage request from request to take-out.
  - **No test runs a real MCP client, and none reads `docs/mcp.md`**; see "Trying it by hand" in this file and
    `docs/verification.md` for what was run by hand and what was not.

## Gotchas

- **A redirect would break the MCP endpoint.** `/api/mcp` and `/api/mcp/` are both routed, because a
  `301` to the other spelling turns the POST into a GET and drops `Authorization`. Do not add a rewrite
  in the proxy, or a trailing-slash-only route in front of it.
- **The MCP view reads the body itself, and needs a `Content-Length`.** It is plain Django, not DRF, so
  none of DRF's parsers, throttles or authentication run. A chunked request (no length) is a `411`,
  because Django would otherwise hand the view an empty stream and the client would be told its JSON is
  bad. The 1 MiB bound is checked from the header before the read and again on it.
- **Never accept a session on the MCP view, and never add a bearer class to DRF.** The two halves of
  "a key works only at `/api/mcp`, a session never does" are that `views.py` reads only
  `Authorization` and that the REST API has no token authentication class.
  `test_a_key_gets_nothing_from_any_rest_or_auth_endpoint` walks every REST endpoint with a key, and
  `test_http.py` sends a cookie alone to the MCP view.
- **Valid JSON is not always storable.** `"\u0000"` makes PostgreSQL raise, and `"\ud800"` is not
  UTF-8 (the view writes such text back escaped, and `call_tool` refuses it in arguments). Without that
  guard a tool that put an argument into a query would answer `-32603` and log an error for what is
  only odd input. The same goes for a number: `1e30` is a whole number to JSON Schema, and sliced as a
  queryset offset it is `DataError: bigint out of range`, so `page` has a `maximum` and `paginate` does not
  ask the database for a page past the end.
- **`structuredContent` is the data, `content` the same data as text.** Do not put different things in
  them. Clients differ on which they show the model, so a tool must work with either.
- **The Origin check needs a real `ALLOWED_HOSTS` in tests.** Django rejects an unlisted `Host` before
  the view, so a rebinding test that does not set `ALLOWED_HOSTS` fails for the wrong reason.
- **The client set-up lines live in three places.** The Profile page builds them (`lib/accessKeys.ts`:
  `claudeCodeCommand`, `jsonConfig`, `curlCommand`), and `docs/mcp.md` and `README.md` show the same ones by
  hand. No test connects them, so change all three together. Do not suggest `--scope project` for Claude Code
  in any of them (it writes the key into a file meant to be committed), and keep the key out of every URL.
  The *easy way* (paste the address into Claude, sign in) is told in four: the Profile card, the tutorial
  (`lib/tutorial.ts`), `docs/mcp.md` and `README.md`. Keep the three steps and the words "Add custom
  connector" the same in all of them.
- **`npx @modelcontextprotocol/inspector` prints the command it runs, key included.** Use a throwaway
  read-only key with it (and revoke it), whether you are testing or following `docs/mcp.md`.
