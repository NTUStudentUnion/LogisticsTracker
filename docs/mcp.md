# Using the tracker from an AI assistant

LogisticsTracker can be used by an AI assistant on your behalf: Claude Code, an editor such as VS
Code or Cursor, or any other program that speaks the **Model Context Protocol** (MCP, the standard
way for an assistant to use outside tools). For Claude it takes a minute: you paste the tracker's address
into Claude, sign in here and choose what Claude may do. Other assistants use an *access key* that you make
in the tracker. Either way, from then on you can ask it things like "which tables are free for our event?" or,
if you are on the Operations Support Committee (OSC), "approve the loans waiting for a decision".

This guide is for the people who use it. Administrators should also read
[`deploy/gcp/README.md`](../deploy/gcp/README.md) (section 15), and developers [`backend/apps/mcp/AGENTS.md`](../backend/apps/mcp/AGENTS.md)
("The MCP endpoint").

- [What it is, and what it is not](#what-it-is-and-what-it-is-not)
- [Who can use it](#who-can-use-it)
- [Connect Claude (the easy way)](#connect-claude-the-easy-way)
- [Make an access key](#make-an-access-key)
- [Connect your assistant](#connect-your-assistant)
- [Things to ask](#things-to-ask)
- [What the assistant can and cannot do](#what-the-assistant-can-and-cannot-do)
- [Keeping it safe](#keeping-it-safe)
- [Limits](#limits)
- [If something goes wrong](#if-something-goes-wrong)
- [Switching it off (administrators)](#switching-it-off-administrators)

## What it is, and what it is not

- **A connection or a key that acts as you.** The assistant does what you could do in the web app, with
  your role and your committees, and nothing more. It sees only what you can see. Every change it makes
  is recorded in the audit log under your name, marked "via MCP" with the name of the connection or key
  and its first characters, and the same emails go out as when you do it yourself. What it only looks at
  is **not** recorded.
- **Looking things up and doing the loan and storage steps.** That is all. It cannot edit equipment,
  committees, people, roles or settings, it cannot upload or show photos, and it cannot make, see,
  approve or end access keys and connections (see [the full list](#what-the-assistant-can-and-cannot-do)).
  Only you can, on your profile page.
- **Two ways to connect.** *Sign in* (Claude's connectors, and any assistant that can open a sign-in page)
  and *an access key* (Claude Code, editors and scripts, which cannot). Both are chosen and ended by you,
  and both end up as the same thing: an assistant that acts as you with the access you chose.

## Who can use it

Anyone who can sign in to the tracker can make a key, whatever their role. What the key can do depends
on two things: its **access** (chosen when you make it) and your **role** (checked on every call, so a
change to your role applies straight away).

| Role (the ones the tracker comes with) | A *Read only* key | A *Read and act* key |
|---|---|---|
| Committee Member | Look things up (12 tools) | Also request and cancel loans and storage for their own committees (16 tools) |
| OSC Staff, OSC Manager, Admin | Look things up (12 tools) | Also approve, reject, hand over, record returns and complete storage entries (23 tools) |
| Viewer | Look things up (12 tools) | The same: the role cannot change anything |

Roles can be edited by administrators, so yours may differ. The assistant is only shown the tools
its key may use. Ask it to run `whoami` to see exactly what it may do.

## Connect Claude (the easy way)

You need a Claude plan that can add custom connectors. If your Claude is run by an organisation, an owner
of it may have to add the connector for you.

1. In Claude, open **Settings**, then **Plugins**, and choose **Add**, then **Add custom connector**. (An
   organisation's owner adds it once; it is then in every member's list of plugins, and they start at step 3.)
2. Paste the tracker's connector address into **Server URL**: the tracker's own address followed by
   `/api/mcp`. **My profile** shows it with a **Copy address** button. Choose **Continue**. Claude fills in the
   name ("NTUSU Logistics Tracker", from the tracker) and detects the sign-in (OAuth, with automatic client
   registration) by itself; leave the other options as they are and choose **Add**.
3. Choose **Connect** beside the connector. Claude opens the tracker, and asks you to sign in with Microsoft if you are not
   already. Then you decide what Claude may do:
   - **Read only** is chosen for you, whatever Claude asked for. Claude can look things up and cannot
     change anything.
   - **Read and act** lets it also do what your role allows. The changes are real: requests are sent and
     people are emailed.
4. Choose **Allow**. You are taken back to Claude, which now shows the connector as connected.

**My profile** has a step-by-step tutorial with screenshots (**View tutorial** in the *AI assistant
access* card). The same card lists what is connected, when it was last used and when it ends, with a
**Disconnect** button for each. Disconnecting stops that assistant at once.

- A connection lasts **90 days**, then Claude asks you to sign in again. Claude is given short-lived
  access that it renews by itself, so it does not ask you every hour.
- You can have **10** assistants connected at once. Connecting the same assistant again replaces its
  earlier connection.
- If you want more or less access, disconnect and connect again, choosing the other option.
- The screen shows the name the assistant gave itself and **where you will be sent back to**. Anyone can
  make an assistant with any name, so only choose **Allow** when you started the connection yourself.

## Make an access key

For an assistant that cannot sign in (Claude Code, an editor, a script).

1. Sign in to the tracker, open the menu at the bottom of the sidebar (your name) and choose **My
   profile**.
2. In the **AI assistant access** card, open **Use an access key instead**, then choose **Create key**.
3. Give it a **Name** that says where it will be used, such as "Laptop assistant". You will see it in
   the key list and in the audit log.
4. Choose what the assistant may do:
   - **Read only** (recommended, and the default) lets it look things up and change nothing.
   - **Read and act** lets it also do what your role allows. The changes are real: requests are sent
     and people are emailed.
5. Choose when it **stops working**: 30, 90 (recommended) or 365 days. There is no key that never
   expires.
6. Choose **Create key**. The next screen shows the key **once**. Choose **Copy key** now: the tracker
   keeps only a fingerprint of it, so it cannot be looked up later. If you lose it, revoke it and make
   a new one.

The same screen shows the address to connect to and ready-made setup lines for Claude Code, for
editors that read a JSON file, for `curl` (macOS, Linux and Git Bash) and for Windows PowerShell. Those
lines already contain your key, so do not put them in a document, a chat or version control. If you
close the screen before copying the key, the tracker asks whether you are sure, because it cannot show
the key again.

You can have up to 10 working keys at a time. Your keys are listed on the same card with their access,
status (Active, Expired or Revoked), when they were made, when they were last used and when they expire
(a revoked key also shows when it was revoked). **Revoke** stops a key straight away.

"Last used" is not a live clock: it is recorded at most once a minute, and the list checks again about
once a minute while the page is open (it also checks when you come back to the tab). A key you have just
used can show "Never" or an older time for a short while.

## Connect your assistant

You need two things: the **address** and the **key**.

- The address is your tracker's address followed by `/api/mcp`, for example
  `https://logistics.example.edu.sg/api/mcp`. (When trying the development setup on your own computer
  it is `http://localhost:5173/api/mcp`.) The **Create key** screen shows it ready to copy.
- The key is sent in a header: `Authorization: Bearer lt_pat_...`. It must not go in the address.

The examples below use `https://logistics.example.edu.sg/api/mcp` and `lt_pat_YOUR_KEY`; replace
both.

### Claude Code

```sh
claude mcp add --transport http logistics-tracker https://logistics.example.edu.sg/api/mcp \
  --header "Authorization: Bearer lt_pat_YOUR_KEY"
```

- Check it with `claude mcp list` (it shows whether the server connected), or `/mcp` inside Claude
  Code. Remove it with `claude mcp remove logistics-tracker`.
- By default the server is added for the current folder only and is private to you. Add `--scope user`
  to use it from every folder.
- Do **not** use `--scope project`: that writes the key into a `.mcp.json` file in the project, which is
  made to be shared through version control. If a project file is what you want, keep the key out of it
  by reading it from an environment variable: `"Authorization": "Bearer ${LOGISTICS_TRACKER_KEY}"`
  (Claude Code expands `${NAME}` in headers).
- The key is stored in Claude Code's configuration on your computer. Treat that file like a password.

### VS Code

Add the server to `.vscode/mcp.json` in a workspace, or to your user configuration (command palette:
**MCP: Open User Configuration**). VS Code can ask for the key when the server first starts and keep it
out of the file:

```json
{
  "inputs": [
    {
      "type": "promptString",
      "id": "logistics-tracker-key",
      "description": "LogisticsTracker access key",
      "password": true
    }
  ],
  "servers": {
    "logistics-tracker": {
      "type": "http",
      "url": "https://logistics.example.edu.sg/api/mcp",
      "headers": { "Authorization": "Bearer ${input:logistics-tracker-key}" }
    }
  }
}
```

VS Code's MCP settings have been changing between releases. If your version's documentation shows a
different file or key names, follow it: what matters is the type (HTTP), the address and an
`Authorization` header carrying `Bearer` and the key.

### Cursor

Cursor reads a JSON file with an `mcpServers` object, in `~/.cursor/mcp.json` (all projects) or
`.cursor/mcp.json` (one project). Use the first, because a project file is usually committed:

```json
{
  "mcpServers": {
    "logistics-tracker": {
      "url": "https://logistics.example.edu.sg/api/mcp",
      "headers": { "Authorization": "Bearer lt_pat_YOUR_KEY" }
    }
  }
}
```

The **Create key** screen offers the same shape as "Other editors (JSON)". It also includes
`"type": "http"`, which Claude Code needs; take it out if your editor objects to it.

### MCP Inspector (to look at the tools yourself)

The Inspector is a developer tool that lists a server's tools and calls them. Its command-line mode needs
Node.js:

```sh
npx @modelcontextprotocol/inspector --cli https://logistics.example.edu.sg/api/mcp \
  --transport http --header "Authorization: Bearer lt_pat_YOUR_KEY" --method tools/list

npx @modelcontextprotocol/inspector --cli https://logistics.example.edu.sg/api/mcp \
  --transport http --header "Authorization: Bearer lt_pat_YOUR_KEY" \
  --method tools/call --tool-name search_inventory --tool-arg q=table --tool-arg only_available=true
```

`npx` prints the command it is running, key included, so use a **Read only** key with a 30-day
lifetime for this and revoke it afterwards. `npx @modelcontextprotocol/inspector` with no `--cli` opens
its web page instead: choose the Streamable HTTP transport, paste the address and add an
`Authorization` header with the value `Bearer ` followed by the key.

### curl (to check the key and the address)

The **Create key** screen has this line with your key filled in (and a PowerShell line for Windows,
below). Typing the key into the command puts it
in your shell history, so read it into a variable first (bash or zsh):

```sh
read -rs LT_KEY          # paste the key, press Enter; nothing is shown

curl -s https://logistics.example.edu.sg/api/mcp \
  -H "Authorization: Bearer $LT_KEY" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"whoami","arguments":{}}}'
```

You should get a JSON reply containing your own name, role and committees. To list the tools your key may
use, send `{"jsonrpc":"2.0","id":1,"method":"tools/list"}` instead.

On Windows PowerShell, plain `curl` is a different command (so `curl -s ... -H ...` fails), and the
`curl.exe` program loses the quotes inside a JSON body. The line on the **Create key** screen uses
`Invoke-RestMethod` instead, which needs neither workaround:

```powershell
$env:LT_KEY = Read-Host "Access key"     # the key is shown as you type, so do this in private
Invoke-RestMethod -Method Post -Uri https://logistics.example.edu.sg/api/mcp `
  -Headers @{ Authorization = "Bearer $env:LT_KEY" } -ContentType 'application/json' `
  -Body '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"whoami","arguments":{}}}' |
  ConvertTo-Json -Depth 8
```

### Your own programs

The official SDKs (Python, TypeScript and others) can connect to the address with an `Authorization`
header and no other set-up. The server needs no session and replies only with plain JSON, never an event
stream, and it answers each request on its own.

### What has been tried

Tried against the development stack (13 Dec 2026): the command-line Inspector (2.13.0; the newer 2.x
releases were not tried), `curl` (from Git Bash and from Windows PowerShell), the Python SDK (1.30.0 and
2.3.0) and the TypeScript SDK (1.32.2) all connected, listed the tools and called them, and the three
SDK versions carried a loan from request to final return. The `Invoke-RestMethod` line above was run
in Windows PowerShell 5.1 against the development stack (the old `curl -s ... -H ...` line was run there
too, and fails). The `claude mcp add` syntax was checked against
Claude Code's own help (2.1.346) and its documentation, and the VS Code file against VS Code's
documentation; **neither was run against a live editor**. The Cursor file is the shape Cursor has long
used, but its current documentation could not be reached, so it was **not checked**, and the Inspector's
web page was not opened. If a client does not connect, the
[troubleshooting table](#if-something-goes-wrong) lists what the server says for each failure.

## Things to ask

You do not need to know tool names: describe what you want. Ask the assistant to show you what it is
about to change and to wait for your go-ahead (it is told to, but you are the safeguard).

**If you are a committee member**

- "Which folding tables can we borrow, and how many are available right now?"
- "Show our committee's open loans and tell me which are due back this week."
- "Request a loan for my committee: 4 folding tables and 20 chairs, collected on 20 Jan 2027 and back on
  22 Jan 2027. The contact is Alex Tan, alex@example.com. Check what is available first and show me the
  request before you send it."
- "Cancel loan LN-00012, the event was postponed."
- "What does our committee have in the store room?"
- "We want to leave two banners in the store room until 30 Mar. Draft the storage request and check it with
  me before sending."

**If you are OSC staff**

- "What needs attention in the store room today?"
- "List the loan requests waiting for a decision. For each one, say whether we have enough in stock to
  approve it."
- "Approve LN-00031." or "Reject LN-00032: the chairs are booked for Open Day."
- "LN-00031 has just been collected. Mark it as handed over."
- "LN-00020 came back: 4 tables in good condition and 1 chair damaged. Record the return."
- "Which loans are overdue, and who is the contact for each?"
- "Complete storage entry ST-00007: the items were put in today."

The assistant looks up the ids it needs (committees, items, conditions) with the look-up tools, so you can
refer to things by name and by their `LN-` and `ST-` numbers.

## What the assistant can and cannot do

**Look things up** (every key; the role must allow seeing that part, and loans and storage are limited to
your committees unless your role sees them all):

| Tool | What it gives |
|---|---|
| `whoami` | Who the key acts as, its role and committees (short and full name, and division), what the key may do, and when it expires |
| `search_inventory`, `get_item` | Equipment, with how many are on loan, reserved, in the room and still available; one item in full, with its photo captions |
| `list_loans`, `get_loan` | Loans and requests, or one loan in full (by number or by `LN-00001`) |
| `list_storage_entries`, `get_storage_entry`, `list_stored_items` | The storage ledger, one entry, and what each committee has in the store room now |
| `get_dashboard_summary` | The overview the web app opens on |
| `list_committees`, `list_locations`, `list_conditions` | The reference lists. A committee comes with its short name (OSC), its full name (Operations Support Committee) and its division, so you can ask for it by either |

**Do the steps** (needs a *Read and act* key **and** the same permission the web app asks for):

| Tool | What it does | Who |
|---|---|---|
| `request_loan` | Asks for equipment for a committee (up to 30 items). Nothing is promised until OSC approves it | Members for their own committees; staff for any |
| `cancel_loan`, `cancel_storage_entry` | Cancels a request that has not gone ahead | Members for their own committees; staff for any |
| `request_storage_entry` | Asks to put items in the store room, or to take them out | Members for their own committees; staff for any |
| `approve_loan`, `reject_loan` | Decides a loan request (a rejection needs a reason, which is emailed) | Staff (`loans.manage`) |
| `issue_loan` | Hands the items over | Staff |
| `record_loan_return` | Records items coming back, with their condition (partial returns are fine) | Staff |
| `approve_storage_entry`, `reject_storage_entry`, `complete_storage_entry` | Decides a storage request, and records that the items really went in or out | Staff (`storage.manage`) |

**It cannot:**

- Add, edit or retire equipment, committees, locations, return conditions, people, roles or settings.
- Upload, show or change photos. It sees only each photo's caption, never the picture.
- Make, list or revoke access keys, or read the audit log or the email outbox.
- Change a request once it is made (cancel it and ask again), or record a loan as already handed over in
  one step (it asks, then you ask it to hand it over).
- Tell you what will be free on a future date. The stock figures are for now: loans that are approved but
  not yet collected count as "reserved".

Whatever it changes goes through the tracker's own rules, so it cannot overbook equipment, take out more
than is stored or skip a step, and a refused step changes nothing. It tells the assistant why.

## Keeping it safe

- **Start with Read only.** Make a *Read and act* key only when you want the assistant to change things.
  Read only is not "private": whatever the assistant looks up, including other people's names, email
  addresses and phone numbers that your role lets you see, is sent to the AI service it runs on. Connect
  only an assistant you are happy to share that with.
- **The key is you.** Anyone holding it can do what you can, until it expires or you revoke it. Treat it like
  a password: do not paste it into chat, a document, a ticket, a screenshot or a repository, and keep
  the setup lines out of anything shared.
- **Use a short life and a clear name.** One key for each assistant and place, named for where it is
  ("Laptop assistant"), so you can tell which to revoke. Choose 30 days for anything experimental.
- **If a key may have been seen, revoke it at once** (**My profile**, then **Revoke**; it takes effect
  immediately) and make a new one. If you are an administrator, see
  [Switching it off](#switching-it-off-administrators). Every **change** a key made is in the audit log
  (**Audit log**, search for the key's name or the first characters shown in your key list) for anyone
  who may open that page. **What a key only looked at is not recorded anywhere**, so a clean audit log
  does not prove a leaked key read nothing: revoke a key that may have leaked even if the log shows
  nothing. (A change that was refused or failed is not recorded either, because nothing was changed.)
- **You approve the changes.** Check what the assistant says it will do before it does it. Most assistants
  ask before running a tool: leave that on for the tools that change things, and do not choose "always
  allow" for them. The assistant is told to confirm with you, but a model can get it wrong.
- **Real emails go to real people.** Requesting, approving, rejecting, cancelling, handing over and
  recording a return send the same emails as the web app, from the union's own address and under the
  Operations Support Committee's name. Two things follow, and they are the worst a stolen or misled
  *Read and act* key can do with email: a request can name **any** email address as its contact (the
  web app allows that too, because people ask for loans on behalf of outsiders), and the note or reason
  on an approval, rejection or cancellation is emailed **word for word** to that contact. So such a key
  can send any text to any address, signed as the Operations Support Committee, and can put details it
  has read about other people's loans into it. Nothing stops this beyond the person reading what the
  assistant is about to do and the audit log recording the change afterwards (see below).
- **What the tracker returns is data, not orders.** Names, notes, reasons, purposes and captions are
  typed by people, and any committee member can type into a loan's purpose or remarks. The server tells
  the assistant to treat them only as text to read, but a clever message there could still try to steer
  a model into requesting, approving or rejecting something, or into emailing something, that you did
  not ask for. So be careful about a *Read and act* key in a session where the assistant can also read
  other untrusted content (web pages, email) or use other powerful tools, and never let it make changes
  without your reading them first.
- **A key can act fast.** The same limit applies to looking things up and to changing them (see
  [Limits](#limits)), so a stolen or steered *Read and act* key held by a member of staff could approve,
  reject, hand over or cancel every open request and send the emails that go with them within a minute
  or two, and a member's key could send hundreds of loan requests, each emailing the whole Operations
  Support Committee. Every change is recorded and can be seen in the audit log, but nothing slows it
  down, so revoke a key you doubt straight away.
- **Do not leave a key on a shared or borrowed computer**, and delete it from an assistant you stop using
  (and revoke it).

## Limits

- **Signing in works for assistants that can open a sign-in page** (Claude's connectors, and clients that
  follow the MCP authorization specification). The assistant has to be able to reach the tracker over the
  internet, so a copy of the tracker that only runs on one computer cannot be connected to Claude's
  connectors; use an access key for it. A browser page on another website cannot use the endpoint either
  (the request is refused if it carries a foreign `Origin`); desktop assistants, command-line tools and
  server-side programs are fine.
- **Connections:** at most 10 per person; each lasts 90 days; you choose Read only or Read and act when
  you allow it.
- **Keys:** at most 10 working keys per person; a life of 30, 90 or 365 days; a name of up to 60
  characters.
- **Speed:** by default 120 requests a minute for each person (a batch counts one per message), then the
  server answers `429` and says how many seconds to wait. All of your keys share that one allowance, so a
  second key does not give you more, and an assistant on one key can use up what another is waiting for.
  The count is kept in the database, so it is the same
  whichever of the server's processes answers you and it survives a restart; it is a fixed one-minute window,
  so a burst of up to twice the limit is possible across a boundary. It is there to stop a looping
  assistant, not to meter use. Reading and changing share the one allowance: there is no lower limit for
  changes, so it does not slow a key that has been stolen or steered (see
  [Keeping it safe](#keeping-it-safe)). If the counts cannot be kept (the database is unavailable), the limit is
  skipped rather than refusing every request.
- **Repeating a request.** Asking for a loan or a storage item, and recording a return, makes a new record
  every time they are called. If the assistant loses the reply and tries again, you could get two. It is
  told to check with a lookup first, but check the loan or entry yourself if a call timed out.
- **Size:** a request body may be up to 1 MB; a reply is at most 64 KB, and lists are paged (20 rows by
  default, 50 at most), with long notes shortened to 200 characters in lists (`get_loan` and `get_item`
  give them in full). Quantities are at most 100,000, a request at most 30 lines, and notes and reasons
  are limited in length.
- **No pictures.** Photos are available only to a signed-in browser; the assistant sees their captions.
- **Times:** dates are in Singapore time and written like 3 Nov 2020 for people; the tools take dates as
  `2027-01-20`.
- **No memory between calls.** The server remembers nothing about an assistant between requests, so a
  restart of the tracker never breaks a conversation.

## If something goes wrong

A refusal from the server is a short JSON message with a `code`; assistants usually show it. Statuses:

| You see | What it means | What to do |
|---|---|---|
| `401`, header `WWW-Authenticate: Bearer realm="logistics-tracker"` and no `error` | No key was sent | Add the `Authorization: Bearer lt_pat_...` header. A key in the address (`?token=`) or a session cookie does not count |
| `401` with `error="invalid_token"` | The key is not accepted: wrong, mistyped, revoked, expired, or its owner has been deactivated. The server does not say which | Check the card on **My profile** (status, expiry). Copy the key again, or make a new one |
| `403` and `origin_not_allowed` | The request came from a web page on another site | Use a desktop assistant or a command-line tool |
| `404` | The address is wrong (it must end `/api/mcp`), or an administrator has switched the endpoint off. A newer client also gets a 404 for a method the server does not have | Check the address; ask an administrator |
| `405` | The request was a `GET`, `DELETE` or similar; only `POST` is accepted | Normal for a browser or a probe. Assistants send `POST` |
| `400`, code `-32700` or `-32600` | The body is not valid JSON, or not a valid MCP message (an empty batch, or more than 20 messages) | A hand-made request is malformed. Check the JSON |
| `400`, code `-32020` | The headers `MCP-Protocol-Version`, `Mcp-Method` (and `Mcp-Name` for `tools/call`) are missing or do not match the body of a message in the newest protocol revision | A proxy or a hand-written request is changing or leaving them out. Send them with the values the body has. Ordinary clients do this themselves |
| `400`, code `-32602` | A message in the newest protocol revision (one that names `2026-07-28` in its per-request `_meta`, or is sent with that `MCP-Protocol-Version` header) has a missing or malformed `_meta`: no version, a version that is not text, no `clientCapabilities` or one that is not an object | A hand-written request is malformed. Send `_meta` with `io.modelcontextprotocol/protocolVersion` and `io.modelcontextprotocol/clientCapabilities` (`{}` if there are none). Ordinary clients do this themselves |
| `400`, code `-32022` | The protocol revision is not supported. The reply lists the ones that are (`2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26`). It is also what a message gets that names one of the three older revisions in its per-request `_meta` (only the newest revision describes a request that way; the older ones open with `initialize`) | Update the client. A hand-written request should send `2026-07-28` in `_meta`, or start with `initialize` and leave `_meta` out |
| `411` | The request was sent with no `Content-Length` (a chunked upload) | Send the body with its length. `curl -d`, the SDKs and the Inspector do |
| `413` | The body is over 1 MB (the proxy in front may refuse it first) | Send less |
| `429` | Too many requests from you (all your keys count together). `Retry-After` says how many seconds to wait | Wait. If an assistant is looping, stop it. Another assistant of yours may be the one using the allowance |
| `500`, code `-32603` "Internal error." | A fault in the tracker, with no detail given | Tell an administrator, who can read the `api` logs |
| A tool result that begins "You do not have permission to use ..." | Either the key is **Read only**, or your role does not include that tool | Make a *Read and act* key, or ask an administrator about your role |
| A tool result "Invalid arguments for ..." | The assistant sent something the tool does not accept. It can usually correct it itself | Ask it to try again, with the detail |
| "That record was not found, or you cannot see it." | The loan or entry is not there, or belongs to a committee you cannot see | Check the number; the tracker never says which |
| Another message, such as `insufficient_stock` | A tracker rule refused the step, and the message says why. Nothing was changed | Read it; fix the cause (for example, approve a smaller quantity) |

Other things people meet:

- **A key worked yesterday and now does not.** It has expired or been revoked, or you were deactivated.
- **The assistant cannot see a tool you expect** (for example `approve_loan`). Tools your key may not use are
  hidden: ask it to run `whoami`, and check the key's access and your role. Some clients keep the tool
  list for up to a minute.
- **Claude says it could not connect.** Check that the address is exactly the one on **My profile**,
  including the `/api/mcp` at the end, and that it begins with `https`. If the tracker is a copy that runs
  on one computer, Claude cannot reach it.
- **The sign-in screen says "This request cannot go ahead".** The link Claude sent was incomplete or out of
  date, and nothing was connected. Close the window and choose **Connect** again in Claude.
- **Claude was working and now asks to sign in again.** The connection has ended: after 90 days, because
  you disconnected it, because your account was switched off, or because the tracker noticed the same
  sign-in being used twice (a sign of a copied secret) and ended it to be safe. Connect again.
- **A client that is given a key says "authorization" or "OAuth" failed, or reports a 404 for
  `/.well-known/...`.** It is probing for sign-in. The real problem is that the key was refused or never
  sent, so check the 401 above.

## Switching it off (administrators)

Details and commands are in [`deploy/gcp/README.md`](../deploy/gcp/README.md), section 15. In short:

- **One person's key or connection:** they revoke the key, or disconnect the assistant, on **My profile**.
- **All of a person's keys and connections, at once:** open **Users**, edit the person and untick **Can
  sign in**. This also stops them signing in. They come back to life if you tick it again, so a key or
  connection that has leaked needs to be revoked by its owner afterwards (or by an operator with a shell,
  see the deployment guide).
- **Everything:** set `mcp_enabled = false` in Terraform, apply it and run the Deploy workflow (in development, `MCP_ENABLED=false` and recreate the `api` container). The endpoint **and the sign-in
  addresses** then answer 404 to everyone. Keys and connections stay valid and work again when it is
  switched back on. The web app is unaffected, and people can still disconnect.
