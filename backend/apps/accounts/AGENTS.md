# Accounts app: access keys and OAuth (`backend/apps/accounts`)

Microsoft sign-in (which tenant and claims are trusted), personal access tokens (shown to people as access keys) and the OAuth sign-in for assistants. Users, roles and the permission registry are described in `backend/AGENTS.md`; the endpoint that accepts these credentials is in `backend/apps/mcp/AGENTS.md`.

## Microsoft sign-in: which tenant and which claims are trusted (`microsoft.py`, `services.py`)

Sign-in finds the person's invitation by the email-shaped claims of the Entra ID token. Those claims
(`email`, `preferred_username`, `upn`, `emails`) are written by whoever administers the tenant that issued the
token, so they identify someone **only when that tenant is the union's own**. In order:

1. `resolve_microsoft_sign_in` first asks `microsoft.tenant_is_allowed(claims)` (inside the service, so no caller
   can skip it; the view only maps the error to `/login?error=wrong_tenant`). It **fails closed**: a blank
   `MS_TENANT_ID` allows nobody; `common`, `organizations` and `consumers` allow nobody unless `DEBUG` is on;
   a tenant ID requires `tid` to equal it; a domain name requires a `tid` and a `preferred_username` in that
   domain. With `MS_EXTRA_TENANT_IDS` set (other directories the owner trusts, by ID), `tid` must be
   `MS_TENANT_ID` or one of them. Nothing else is read before this passes.
2. `settings.py` refuses to start with one of those three aliases when `DEBUG` is off (blank is fine: the Cloud
   Run image runs without Microsoft settings). The alias set is written in `settings.py` and in
   `microsoft.MULTI_TENANT_ALIASES`; a test holds them equal. It also refuses, in any mode, an entry of
   `MS_EXTRA_TENANT_IDS` that is not a GUID, and a list next to an `MS_TENANT_ID` that is not one.
3. Only then are claims used: the person is looked up by `oid` (or `sub`) first; otherwise the invitation is
   matched by `preferred_username`, `upn`, `email`, `emails`, **in that order** (the sign-in name before the
   mailbox address, so a person whose sign-in name matches an invitation is never bound to someone else's by
   their mailbox address). The `email` claim is kept as a fallback because an invitation is sometimes typed as a
   mailbox alias that differs from the sign-in name; inside the verified tenant its administrators set it.
   **For a token from an extra directory only the sign-in name is matched** (`candidate_emails(claims,
   mailbox=False)`, chosen by `microsoft.is_home_tenant`): a sign-in name must be in a domain verified in the
   directory that issued it, and only one directory can verify a domain, so another directory cannot present the
   home directory's names; a mailbox address is typed freely by that directory's administrators and could name
   a pending invitee. So people from an extra directory are invited by their sign-in name.

**Several directories (`MS_EXTRA_TENANT_IDS`).** One directory: MSAL's authority is that directory, and Microsoft
itself accepts only its accounts. With a list: the authority is `organizations` (`microsoft.authority()`), which
accepts any work account, so `tenant_is_allowed` is then the only lock, and the app registration's supported
account types should be "Multiple Entra ID tenants", allowing only the same directories (a second lock, at
Microsoft). Added at the owner's request on 15 Dec 2026, for a second directory whose people use the site.

Tests: `tests/test_auth.py` ("Which tenant, and which claims, sign-in trusts"), `apps/core/tests/test_settings.py`.

## Personal access tokens (`apps/accounts`)

A person lets their AI assistant act as them with a *personal access token* (shown to people as an
"access key"). This section is the credential; the MCP endpoint that accepts it is a separate app
and is not part of the REST API.

| File | Role |
|---|---|
| `tokens.py` | Pure helpers, no database: the format (`TOKEN_PREFIX`), `generate_token`, `hash_token`, `has_token_format`, `display_prefix`, `parse_bearer_header`, `redact` (any key in a text becomes `lt_pat_[removed]`). |
| `models.py` | `AccessToken`, `TokenScope` (`read`, `read_write`), `TokenStatus` (`active`, `expired`, `revoked`). |
| `services.py` | `create_token(user, name=, scope=, expires_in_days=)` returning `IssuedToken(token, secret)`, `revoke_token(token, actor)`, `authenticate_bearer(raw)` returning `(token, user)` or `None`, `clean_token_name`. |

**Rules.**

- **Format and storage.** `lt_pat_` plus 43 URL-safe characters from `secrets.token_urlsafe(32)` (256 bits).
  Only the SHA-256 hex digest is stored (`token_hash`, unique, so it is also the lookup index) with an
  eight-character non-secret `prefix` for display. The raw token comes out of `create_token` exactly once and
  can never be recovered; a lost key is replaced, not looked up.
- **Valid only at `/api/mcp`.** DRF's only authentication class is the session
  (`SessionAuthentication401`), so a `Bearer` header is ignored by every REST and `/api/auth` endpoint
  and the request is a `401`. Only the MCP view calls `authenticate_bearer`, and it accepts nothing else.
- **Effective permissions** (`AccessToken.effective_permissions`) are the owner's **current** role
  permissions (none once the owner is deactivated) intersected with the token's scope, evaluated from a
  token loaded for the request, so a role edit or a deactivation takes effect on the next call. A
  `read` token holds only `READ_ONLY_CODES`: the permissions flagged `read_only=True` in
  `apps/accounts/permissions.py` (the `*.view*` codes and `audit.view`). The flag defaults to False, so a
  new permission stays out of reach of read tokens until someone decides otherwise. A token never has
  permissions of its own, and committee scoping stays the owner's.
- **Authentication** (`authenticate_bearer`) answers `None` for an unknown, malformed, revoked or
  expired token and for one whose owner is inactive; the caller answers one identical `401`, so nobody
  learns which. It looks the token up by hash. `last_used_at` is written at most once a minute with a
  conditional `UPDATE`, **made in `transaction.on_commit`** (at once when there is no transaction): the
  request runs in one transaction, so an `UPDATE` made where it is asked for would hold the key's row lock
  for the whole tool call, queueing parallel calls from the same assistant and making a revoke wait. A
  request that is rolled back therefore leaves no mark; tests that look at `last_used_at` need
  `django_capture_on_commit_callbacks(execute=True)`. The hook runs in autocommit, so it holds the row for
  one statement and no longer; but it runs **before the response is sent**, and a revoke in progress
  (`revoke_token` locks the row `FOR UPDATE` until its own request commits) used to make that `UPDATE`
  queue behind it, so the assistant's reply waited for the revoke (milliseconds, bounded by the other
  request, never indefinite, but a wait for a display field). `_write_last_used` therefore selects the row
  `FOR UPDATE SKIP LOCKED` (in a one-statement atomic block) and **skips the write when the row is locked**;
  the next call writes it. The behaviour is shown with real connections in
  `apps/accounts/tests/test_token_touch.py` (the write skips and returns while another transaction holds the
  row; it fails by waiting against a plain `UPDATE`; eight simultaneous writers leave the field set, once).
- **Limits.** At most 10 active (not revoked, not expired) tokens per person (`MAX_ACTIVE_TOKENS`, a
  `409` `token_limit`; the owner's row is locked so two requests cannot both slip under). Expiry is
  30, 90 (default) or 365 days (`TOKEN_EXPIRY_DAYS`); there is no never-expiring token. The name is
  required, at most 60 characters, and may not contain `lt_pat_` (a pasted key would otherwise land in
  lists and the audit log).
- **Revoking** is soft: `revoked_at` is set and the row stays for the audit trail. It is idempotent
  and only the owner may do it. Deactivating the user is the administrator's kill switch.
- **Managing keys** is `AccessTokenViewSet` (`/api/v1/me/tokens/`, in `api.py`): list, create, and
  `DELETE` to revoke, for any signed-in person's *own* keys (other people's are a `404`). It names
  `SessionAuthentication401` as its only authentication class, so a key can never mint, list or
  revoke keys. The create response is the only place the key appears and is sent `Cache-Control:
  no-store`. See `backend/AGENTS.md` (API conventions) for the shapes. The web app's screens for it (the *AI assistant access* card
  on the Profile page, and the "via MCP" marker on the Audit page) are described in `frontend/AGENTS.md`.
- **Keys are useless on the REST API, and a test enforces it.** `test_token_api.py` walks every DRF
  endpoint under `/api/v1/` and `/api/auth/` (`EndpointEnumerator`, so a new route is covered without
  anyone remembering) and requires each to answer a request carrying an administrator's key exactly as
  it answers a stranger, and `401` unless it is on the short list of public endpoints. Adding an
  endpoint that answers without sign-in therefore fails that test until the list is updated on purpose.
- **Audit.** `token.created` and `token.revoked` against the token (entity `accesstoken`): the summary
  holds the name and the scope, never the secret or the hash.
- **The secret must not leak.** `IssuedToken.secret` is left out of `repr`; `create_token` and
  `authenticate_bearer` carry `@sensitive_variables()` (Django's debug page and error reports then
  show their locals as asterisks; keep it the decorator nearest the `def`, inside `@transaction.atomic`);
  `AccessToken.__str__` is the name and owner id; nothing logs a token or its hash; there is no
  admin registration for the model. The test that feeds a failing `create_token` through Django's
  error-report filter was checked to fail when the decorator is removed.
- **A key sent in the URL is not kept in the request log.** The endpoint ignores `?token=...` (a `401`), but a
  client that does it by mistake has already put the key in the request line, which web servers log. So
  production's gunicorn access log (`access_log_format` in `deploy/gcp/gunicorn.conf.py`) records the method, the
  path and the protocol and **leaves the query string out** (for every request, so search terms are not kept
  either), and the dev server's `django.server` logger (named in `LOGGING`, which
  replaces Django's default handler for it, so its format is restated there) carries
  `accounts.logfilters.RedactAccessKeys`, which rewrites `lt_pat_...` in a record to `lt_pat_[removed]`.
  `test_log_redaction.py` covers the filter, the configured handler and the Dockerfile format, and was checked
  to fail without either. Found when the api log was grepped for `lt_pat_` after the verification run.
  **On Cloud Run this holds for gunicorn's own log only.** Cloud Run itself writes a request log entry for
  every request (`run.googleapis.com/requests`) with the full URL, query string included, and nothing in the
  application can change that. A key sent in a URL there is therefore readable by whoever may read the
  project's logs; the remedy for such a key is the same as for any leaked one, revoke it. (From Cloud Logging's
  `HttpRequest.requestUrl`, which is documented to include the query portion; not seen in a real project's log.)

## OAuth sign-in for assistants (`apps/accounts/oauth*.py`, `apps/mcp/oauth_views.py`)

A Claude connector (or any client that speaks the MCP authorization specification) connects without a key:
the person pastes the connector address into Claude, the assistant discovers how to sign in, the person
approves it on a consent screen and **chooses** what it may do, and the assistant is handed tokens. It
was added at the owner's request on 14 Dec 2026 (section 2 of the root `AGENTS.md`). **It adds no new kind of power**: what comes
out of it is an `AccessToken` row (with `connection` set), so the endpoint, the permission rule (the
owner's *current* role intersected with the scope), the `via` audit label and the rate limit are exactly a
key's. Only how it is obtained and how long it lasts differ.

| File | Role |
|---|---|
| `models.py` | `OAuthClient` (an assistant that registered itself: name, redirect URIs; it has no "last used" field, and whether a client was ever approved is read from its connections), `OAuthConnection` (one person's consent for one client: `scope`, an eight-character stable `prefix` that names it in the audit log, `refresh_hash`, `previous_refresh_hash`, `alternate_refresh_hash` and `refresh_rotated_at`, `expires_at`, `revoked_at`) and `OAuthCode` (a single-use authorisation code, hashed). `AccessToken.connection` is a nullable FK; an OAuth access token is an `AccessToken` row that has one. |
| `oauth.py` | **All the rules**, so the web page and the protocol views cannot disagree: the discovery documents, redirect rules, `register_client`, `parse_authorization_request`, `approve` / `deny`, `exchange_code`, `refresh`, `disconnect`, `revoke_by_token`, `listed_connections`. Secrets live in memory here only; the functions that hold them carry `@sensitive_variables()`. |
| `oauth_api.py` | The consent screen's API, session sign-in only: `GET`/`POST /api/v1/oauth/authorization/` and `GET /api/v1/me/connections/`, `DELETE /api/v1/me/connections/{id}/` (`backend/AGENTS.md`, API conventions). |
| `apps/mcp/oauth_views.py` | The endpoints an assistant itself calls, plain Django like the MCP view: the two discovery documents, `POST /api/oauth/register`, `POST /api/oauth/token`, `POST /api/oauth/revoke`. They answer `404` when `MCP_ENABLED` is off. |
| `frontend/src/pages/oauth/ConsentPage.tsx` | The consent screen, a SPA route (`/oauth/authorize`) outside the app shell; `frontend/AGENTS.md`. |

**The flow.**

1. An unauthenticated call to `/api/mcp` is a `401` whose `WWW-Authenticate` carries `resource_metadata`
   (`{PUBLIC_BASE_URL}/.well-known/oauth-protected-resource/api/mcp`); a client that was handed a key never
   needs it.
2. The client reads that document (the resource, and the authorization server), then
   `/.well-known/oauth-authorization-server`: issuer `PUBLIC_BASE_URL`, `authorization_endpoint`
   `{base}/oauth/authorize` (**the SPA route**), `token_endpoint` `{base}/api/oauth/token`,
   `registration_endpoint` `{base}/api/oauth/register`, `revocation_endpoint`, `code_challenge_methods_supported`
   `["S256"]` only, `token_endpoint_auth_methods_supported` `["none"]` (public clients), scopes `mcp:read` and
   `mcp:act`, `authorization_response_iss_parameter_supported`, and `service_documentation` (the tutorial).
   Every address is built from `settings.PUBLIC_BASE_URL`, never from the request's `Host`.
3. **Registration** (RFC 7591) is open, which is what dynamic registration is, so it is bounded: a global
   limit of 60 registrations a minute (`ratelimit.charge_shared`), at most 5000 clients, at most five redirect
   URIs of 512 characters each, a body of at most 16 KB (`411` without `Content-Length`, `413` over). **Filling
   the table with junk cannot lock real assistants out** (`register_client`): a client that nobody ever approved
   (no connection, past or present, and no authorisation code still in flight) is removed after 12 hours
   (`UNAPPROVED_CLIENT_LIFETIME`), and when the table is full the oldest such clients are removed to make room.
   A client a person has connected is never removed this way. Each registration deletes at most
   `CLIENT_CLEANUP_BATCH` (20) clients, so its work stays small however full the table is; `503` is answered
   only when every client is in use. The clearing is committed even when the answer is `503`. `approve` locks the
   client's row and the clearing skips a locked row, so a client cannot vanish from under an approval (one
   removed a moment earlier is refused with `unknown_client`). A client proves nothing about who it is, and the consent
   screen says so: it shows the name the client gave and **where the answer goes**.
4. **Redirect rules** (`clean_redirect_uri`): `https` to any host; `http` only to a loopback address (the
   port may vary, RFC 8252); an app's own scheme (`cursor://`, `vscode://`) except a denylist (`javascript`,
   `data`, `file`, ...); no fragment, no user information. An address the client did not register is never
   redirected to: the problem is shown on the page, and the page offers "go back to the assistant" only when
   the server sent a `return_url`, which it does only once the client and its address are known to be genuine.
5. **Authorization** (`parse_authorization_request`): `response_type` `code`, PKCE `S256` required (a missing
   or malformed challenge is refused), `resource` (if sent) must be `{base}/api/mcp` (a trailing slash is
   tolerated), and a `scope` it does not know is ignored, not an error. The consent screen's `POST` takes
   `decision` `allow` or `deny` and, to allow, `scope_choice` `read` or `read_write`: **what the assistant
   asked for is only shown, the person's choice is what is granted.** It answers `{redirect_url}`: the
   client's address with the one-off code, the `state` and `iss` (RFC 9207). `deny` answers with
   `access_denied`. Approving an assistant that is already connected **replaces** that connection; at most ten
   (`MAX_ACTIVE_CONNECTIONS`) may be connected at once, and the screen says so.
6. **Token** (`grant_type` `authorization_code`): the code (`lt_cod_...`, two minutes, once) is burned the
   first time it is presented, whatever happens after; **presenting a code a second time revokes the
   connection it created** (the real assistant, if it was the first to present it, is cut off along with the
   thief). The PKCE verifier and the exact `redirect_uri` must match, and so must `resource`. The answer is an
   access token (`lt_pat_...`, **one hour**, and never past the connection's end) and a refresh token
   (`lt_rft_...`), `scope` `mcp:read` or `mcp:read mcp:act`, `Cache-Control: no-store`.
7. **Refresh** (`grant_type` `refresh_token`): the refresh token is **replaced each time it is used**; the
   previous one is remembered (`previous_refresh_hash`, with `refresh_rotated_at`, when it was replaced) so that
   **a refresh token used a second time, which means it was copied, revokes the connection, unless it is a
   retry**. The connection itself ends **90 days** after approval (`CONNECTION_LIFETIME`), whatever it is
   doing: there is no connection that never expires, as there is no such key. **The retry grace**
   (`REFRESH_RETRY_GRACE`, 60 seconds, a constant): a client that lost the answer to its refresh (a dropped
   connection, a timeout) or two of its workers that refresh together present the token that was *just*
   replaced. `_refresh` judges it under the connection's row lock, from the row as it is once the lock is held
   (two requests with the same token queue, and the second sees what the first did):
   - the expected token (`refresh_hash`) or the alternate (`alternate_refresh_hash`): a normal rotation. The new
     token is expected, the one used becomes the previous one, and the other, if there is one, is forgotten;
   - the previous token within 60 seconds of `refresh_rotated_at`: **a retry**. It gets a fresh pair, and the
     token of the answer it replays (the one that was expected) is kept as the **alternate**, because that
     answer may have reached the client after all (the two-workers case), so whichever the client keeps works,
     at any later time, until one of the two is used. `previous_refresh_hash` and `refresh_rotated_at` are left
     as they were, so retries do not renew the window, which is counted from the rotation that replaced the
     token. At most two tokens are ever good (a further retry replaces the older alternate); the access token of
     the answer that was never received simply runs out in its hour, like any older access token;
   - the previous token later, or with no `refresh_rotated_at` (a connection last rotated by a release that did
     not write it: no grace, as before): **revoke the connection** (`oauth.disconnected`, "used twice"), the real
     assistant included;
   - any other token: `invalid_grant`, nothing issued, nothing revoked. This is also what a token that was
     retired (the other of the two, once one was used) gets: there is no longer anything to compare it with.

   What the grace costs: someone who holds the previous token, copied within the last minute, gets a working
   pair in place of a revocation, and the real client is not cut off. After the minute the old token is a
   revocation again. In the rare case of two good tokens, whichever is used first retires the other without a
   revocation, so a copy of the retired one is simply refused, not noticed. The token is never in the grace
   window for longer than a minute after a rotation, whatever the client does.
8. **Ending it.** The person disconnects on their Profile page (`DELETE /api/v1/me/connections/{id}/`); an
   assistant may call `/api/oauth/revoke` with its own refresh or access token (RFC 7009, always `200`);
   deactivating the person ends every one (an access token of a deactivated owner authenticates as nothing).
   Disconnecting revokes the connection **and** every access token that belongs to it, in one transaction.

**Rules that keep it safe (and where they are tested).**

- *No new power.* An OAuth access token is checked by `authenticate_bearer` like a key, and its effective
  permissions are the owner's **current** role, cut down to the read-only codes for a `read` connection. It is
  not counted in the ten-key cap and not listed in `/api/v1/me/tokens/` (`connection__isnull=True` on both).
  A key still works only at `/api/mcp`, and so does this token: `test_token_api.py` walks every REST endpoint
  with an administrator's key, and `test_oauth_http.py` does the same with an OAuth access token.
- *Only hashes are stored* (SHA-256: a code, a refresh token and an access token are 256 bits of randomness,
  so there is nothing to brute-force, as for keys). `OAuthCode.__str__` never shows the hash.
- *Burn first, then judge.* The services return a failure **inside** their atomic block (rather than raise)
  so that burning a code or revoking a reused connection commits; the view then answers the error.
- *The consent POST is CSRF-protected* and session-only, so a page on another site cannot approve a
  connection for a signed-in person, and neither a key nor an assistant's token can approve, list or end one.
- *`MCP_ENABLED=false` switches the OAuth endpoints off too* (`404`, as the MCP endpoint); there is no
  separate setting. The consent API and the Profile page stay (a person can still disconnect).
- *Audit:* `oauth.connected` and `oauth.disconnected` against the connection (the summary holds the assistant's
  name and the access, never a secret), and every change an assistant then makes carries `via` `MCP: <name>
  (<prefix>)`, with the connection's prefix.
- Tests: `apps/accounts/tests/test_oauth.py` (the rules: redirects, registration bounds and the registration
  flood, PKCE, code and refresh reuse, the retry grace, expiry, scope, the connection cap, revocation),
  `test_oauth_refresh_concurrency.py` (refreshing together, with real connections and the row lock; checked by
  removing the lock: three of its tests fail), `test_oauth_api.py` (the consent API and the
  connections list), `apps/mcp/tests/test_oauth_http.py` (the protocol views as a client meets them, ending in
  the whole journey: `401` to discovery, registration, consent, token, MCP call, refresh, disconnect).

**Housekeeping** (`apps/accounts/jobs.py`, the job `housekeeping-oauth`, daily, through
`apps.core.housekeeping.delete_in_batches`). It deletes `OAuthCode` rows that expired more than a day ago (the
retention `oauth.py` already uses when it makes a code, long enough for a replayed code to be recognised as a
reuse) and the short-lived `AccessToken` rows that OAuth hands out (`connection` set: one an hour for every
connected assistant) once they expired more than seven days ago. **It never deletes a personal access key (an
`AccessToken` with no connection), revoked or not, an `OAuthConnection`, an `OAuthClient` (unused ones are
pruned by `register_client`) or an audit entry**: those are the audit trail. Tests: `test_housekeeping.py`.

## Testing

- Access keys (`apps/accounts/tests/`): `test_tokens.py` covers the format, the hash-only storage, the
  one-time secret, expiry, revoking, an inactive owner, the cap of ten and the live permissions;
  `test_token_api.py` covers `/api/v1/me/tokens/` and, by walking every REST endpoint with a key, that a key
  is useless anywhere but the MCP endpoint; `test_log_redaction.py` covers the request-log redaction.
- OAuth (`apps/accounts/tests/test_oauth.py`, `test_oauth_api.py`, `apps/mcp/tests/test_oauth_http.py`):
  the three layers of "OAuth sign-in for assistants", above. `test_oauth_http.py` ends in the whole journey over HTTP
  and checks that an OAuth access token is as useless on the REST API as a key. The spa test
  `TestWhoAnswersWhichPaths` writes out which paths Django answers, which are a bare `404` and which get the
  shell, and checks `classify` against it; `oauthProbes.test.ts` compares Vite's lists with Django's; `smoke.sh` check 6 asks a running
  instance for the authorization-server document and for `/authorize`. Frontend: `assistantAccess.test.ts`,
  `tutorial.test.ts` and the `call` tests in `client.test.ts` (`ApiError.body`). **No test runs a real OAuth
  client**; `docs/verification.md` records what was run by hand (the Python SDK and a browser) and what was not.

## Gotchas

- **The authorization endpoint is a SPA route, so the SPA must not claim it and the probe list must not 404 it.**
  `{base}/oauth/authorize` is the consent page, and it is **not** `/authorize` (which is a probe path that is
  deliberately a `404`). The discovery documents name it, and everything in them is built from
  `PUBLIC_BASE_URL`, so a wrong `PUBLIC_BASE_URL` (or `http` behind a proxy that terminates TLS) breaks every
  connector with an error that looks like an address mismatch. Checked in the browser, not only in tests.
