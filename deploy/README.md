# Deploying LogisticsTracker

The whole system runs from Docker. Production is `compose.prod.yaml`; it needs a Linux host with
Docker Engine and the Compose plugin, and nothing else.

**This guide is for that Compose deployment.** To run on Google Cloud instead (Cloud Run, Cloud SQL and Cloud
Storage, deployed from GitHub Actions and built with Terraform), follow [`gcp/README.md`](gcp/README.md); the
sections below that talk about Caddy, `.env` and `compose.prod.yaml` do not apply there. The two run the same
code. Choose by what you would rather look after:

| | Compose (this guide) | Google Cloud ([`gcp/README.md`](gcp/README.md)) |
|---|---|---|
| You run | One Linux host, patched and backed up by you. | Nothing that needs patching: Google runs the platform and the database. |
| Setup | `cp .env.example .env`, `docker compose up`. | A project, Terraform, a GitHub pipeline, a Microsoft app registration: more parts, one time. |
| Cost | The host. | Cloud SQL by the hour whether or not anyone is using the site, plus small amounts for the rest. |
| Database backups | `deploy/backup.sh`, one archive with the photos. | Cloud SQL automated backups and point-in-time recovery; photos are versioned in the bucket. |
| Releases | `git pull` and `up -d --build`; a short outage. | Pushing to `main` tests, migrates, smoke-tests and promotes a revision; the old one serves until the new one passes. |
| Good for | A union or department that already has a server, or wants the simplest thing to reason about. | A committee that does not want a server, and can pay for managed services. |

```
internet ──► web (Caddy: serves the SPA, proxies /api /static /django-admin)
                 └──► api (gunicorn) ──► db (PostgreSQL)
                          └──► media volume (equipment photos)
             worker (sends queued emails, runs reminders and the weekly digest) ──► db
```

Only `web` is published. The API and the database are reachable only on Compose's internal network.
Two Docker volumes hold state: `pgdata` (the database) and `media` (the equipment photos).

## 1. First deployment

```sh
git clone <repository> logistics-tracker && cd logistics-tracker
cp .env.example .env
$EDITOR .env
docker compose -f compose.prod.yaml up -d --build
```

Compose refuses to start until the required values are set, and says which. Set at least:

| Variable | What to put |
|---|---|
| `SECRET_KEY` | A long random value: `python3 -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `POSTGRES_PASSWORD` | A long random value. Keep it URL-safe (letters, digits, `-`, `_`), as it is placed in a URL. |
| `PUBLIC_BASE_URL` | The address people type, no trailing slash, e.g. `https://logistics.example.edu.sg` |
| `ALLOWED_HOSTS` | The hostname from `PUBLIC_BASE_URL`, e.g. `logistics.example.edu.sg` |
| `INITIAL_ADMIN_EMAIL` | Who may sign in first (see section 3) |
| `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET` | From the Entra app registration (section 2) |
| `EMAIL_FROM_ADDRESS` | A real mailbox in your tenant, for Graph email (section 2) |

The `migrate` service runs on every `up`: it applies database migrations and adds any default roles
and lists that are missing. It never overwrites what administrators have edited.

### TLS

Set `SITE_ADDRESS` to choose how Caddy listens:

- **A hostname** (`logistics.example.edu.sg`): Caddy obtains and renews a certificate itself.
  Ports 80 and 443 must be reachable from the internet, and DNS must point at the host.
- **`:80`** (the default): plain HTTP, for when something in front of Caddy (a load balancer, a
  tunnel, a university reverse proxy) ends TLS. Caddy trusts `X-Forwarded-*` headers from private
  network ranges, so Django still knows the original request was HTTPS.

Session and CSRF cookies are HTTPS-only (`SECURE_COOKIES=true`). If you try the stack over plain HTTP
with no TLS anywhere, set `SECURE_COOKIES=false` or sign-in will appear to succeed and then drop you
back at the login page. Do not run that way in production.

### Equipment photos

Photos (up to 8 per item, each re-encoded and stripped of metadata such as GPS location) are private:
there is no public URL and no `/media/` route, and the API serves a photo only to a signed-in person
who may see equipment. `MEDIA_BACKEND` chooses where the files are kept:

| `MEDIA_BACKEND` | Where the files live | What you do |
|---|---|---|
| `filesystem` (the default) | The `media` Docker volume, mounted at `/data/media` in the `api` container | Nothing. `./deploy/backup.sh` includes it (section 4). |
| `gcs` | A Google Cloud Storage bucket named by `GS_BUCKET_NAME` | Create a **private** bucket (public access prevention on). There is no key in `.env`: credentials are Application Default Credentials, so on a Compose host the VM needs an attached service account that can read, write and delete objects in the bucket. The `media` volume stays unused. The backup script cannot see the bucket, so protect it yourself (object versioning, or scheduled copies). |

The API image runs as a non-root user (uid 10001) and creates `/data/media` owned by it. Docker gives
a *new* named volume the ownership of the directory it is mounted over, which is why the `media`
volume is writable with no setup. If you replace the volume with a bind mount (for example
`./media:/data/media`) or reuse a volume that already exists, Docker keeps that directory's own
owner, and you must hand it over once: `sudo chown -R 10001:10001 ./media`. The symptom of getting it
wrong is a failed photo upload with `Permission denied` under `/data/media` in
`docker compose -f compose.prod.yaml logs api`.

Only `api` mounts the volume; the worker never touches photos.

**Upload size.** A photo can be up to 10 MB. Caddy refuses any request body over 1 MB (with a
`413`), because everything else the app sends is a small JSON document, except `POST
/api/v1/items/<id>/images/`, the photo upload, which may carry 12 MB (the photo plus the form
around it). The API then enforces the exact 10 MB limit and says so in plain words. If another proxy
sits in front of Caddy (a load balancer, a university reverse proxy), it must allow 12 MB on that
path too, or uploads will fail there before Caddy sees them. The limits are in `deploy/Caddyfile`.

**Memory.** Decoding a photo takes memory in proportion to its *pixels*, not its file size, so the
10 MB limit does not bound it. The bound is `MAX_PIXELS` (40 megapixels) in
`backend/apps/inventory/images.py`. Measured on the API image, on top of the roughly 75 MB each
process already uses:

| Upload | Extra memory while it is processed |
|---|---|
| A typical 12 megapixel phone photo (JPEG or PNG) | about 80 MB |
| A 40 megapixel PNG without transparency | about 200 MB |
| A 40 megapixel PNG **with** transparency (the worst case) | about 350 MB (Pillow copies the picture to resize it) |

The image runs 3 gunicorn workers, and each can be processing one upload at once, so three worst-case
uploads together need about 1.3 GB. Plan for it:

- Give the API **at least 1 GiB**: enough for one worst-case upload at a time, and two together with
  little to spare. Give it **2 GiB** if you want all three workers covered. On a Compose host, check
  the machine has that much free; if you set a container limit (`mem_limit`), set it at least this high.
- **Cloud Run:** its default of 512 MiB is too small, and the Cloud Run image runs 2 workers, not 3
  (`deploy/gcp/gunicorn.conf.py`). The Terraform module sets 2 GiB, and refuses less than the workers can
  need; see [`gcp/README.md`](gcp/README.md), section 7. If you run the Compose image on a platform of your
  own, set its memory to 1 GiB or more; if memory is tight, set the concurrency to 1 (one request at a
  time per instance, so one decode at a time) or lower `--workers` in `backend/Dockerfile`.
- To make the worst case smaller, lower `MAX_PIXELS`. Memory scales with it, so 20 megapixels roughly
  halves the figures above; a photo with more pixels is then refused, with a message asking the
  person to shrink it.

## 2. Microsoft Entra ID (sign-in and email)

Create one **app registration** in the Entra admin centre (Identity > Applications > App
registrations > New registration).

1. **Supported account types**: single tenant (this directory only). Copy the *Directory (tenant)
   ID* into `MS_TENANT_ID` and the *Application (client) ID* into `MS_CLIENT_ID`. `MS_TENANT_ID`
   must name your own directory: with `DEBUG` off the site refuses to start if it is `common`,
   `organizations` or `consumers`, and a sign-in whose token comes from any other tenant is
   refused (`wrong_tenant`). That matters because sign-in finds the invitation by the email claims
   in the token, and only your own directory's administrators control those: in a multi-tenant
   setup anyone could create a tenant of their own, give an account the address of a pending
   invitation (the first administrator's, say) and sign in as them.
2. **Authentication**: add a **Web** platform with the redirect URI
   `${PUBLIC_BASE_URL}/api/auth/microsoft/callback`, for example
   `https://logistics.example.edu.sg/api/auth/microsoft/callback`.
3. **Certificates & secrets**: create a client secret and put its *value* in `MS_CLIENT_SECRET`.
   Note its expiry date; sign-in and email stop working when it expires, so renew it beforehand.
4. **API permissions**: `User.Read` (delegated) is there by default and is all that sign-in needs.

Sign-in is **invite-only**: someone who authenticates with Microsoft but has not been invited is
turned away. Invite people under *Users* in the app.

### Sending email through Microsoft Graph (`EMAIL_TRANSPORT=graph`)

Using the same app registration:

1. **API permissions** > Add > Microsoft Graph > **Application permissions** > `Mail.Send`, then
   **Grant admin consent**.
2. Set `EMAIL_FROM_ADDRESS` to a mailbox in the tenant (a shared mailbox such as
   `logistics@your-domain` works well).
3. `Mail.Send` as an application permission can send as *any* mailbox in the tenant. Restrict it to
   the one mailbox with an Exchange Online
   [application access policy](https://learn.microsoft.com/graph/auth-limit-mailbox-access) (or RBAC
   for Applications) so a leaked secret cannot impersonate other people.

To use ordinary SMTP instead, set `EMAIL_TRANSPORT=smtp` and the `SMTP_*` variables. If email is not
arriving, *Email outbox* in the app shows every message, its status and the last error, and lets
administrators retry it.

## 3. The first administrator

On first start the seed step invites `INITIAL_ADMIN_EMAIL` with the built-in Admin role. Open the
site, choose *Sign in with Microsoft* using that account, then invite everyone else under *Users*
and give them roles and committees. Change `INITIAL_ADMIN_EMAIL` afterwards if you like; it only
matters while no administrator exists.

### If nobody can sign in (break-glass)

People have no passwords, so a broken Microsoft setup (an expired client secret, a wrong tenant)
locks everyone out, including administrators. To recover, create a temporary administrator with a
password and use the Django admin:

```sh
# 1. In .env set ENABLE_ADMIN=true, then:
docker compose -f compose.prod.yaml up -d
# 2. Create the account (you are prompted for a password):
docker compose -f compose.prod.yaml exec api python manage.py createsuperuser --email you@example.com --display_name "Your Name"
# 3. Sign in at https://<your-site>/django-admin/ with that email and password.
```

The same session works in the app itself, so you can then fix the Microsoft settings or invite
people. Afterwards, deactivate that account, set `ENABLE_ADMIN=false` again and redeploy. Leave the
Django admin off in normal operation. (On Google Cloud there is no `exec`; the same recovery, and a
password-free one that comes first, are in [`gcp/README.md`](gcp/README.md), section 8.)

## 4. Backups

Two things hold state: the database and, with the default `MEDIA_BACKEND=filesystem`, the `media`
volume of equipment photos. The images are rebuilt from git. One command backs up both into a single
archive, so a database and the photos it refers to cannot get separated:

```sh
./deploy/backup.sh                        # writes ./backups/logistics-YYYYMMDD-HHMMSS.tar.gz
BACKUP_DIR=/mnt/backups KEEP_DAYS=30 ./deploy/backup.sh
```

The archive holds `database.sql` (a `pg_dump`) and `media/` (a copy of the photo volume); `tar -tzf`
lists it. The host needs only Docker, `tar` and `gzip`. The photos are read by a throwaway container
of the API image, so the backup works whether or not the API is running. The script needs free disk
space in `BACKUP_DIR` of about the size of the uncompressed data, for its scratch copy.

**Run it when nobody is editing.** The database is dumped first and the photos copied second, and the
two are not one snapshot, so a change made while the backup runs can leave them slightly out of step.
A photo *uploaded* meanwhile can be a file that no row refers to, which is harmless (the
`prune_item_images` command removes it). A photo *deleted* meanwhile can leave a row whose file is
missing: after a restore that photo is listed but does not load, and you delete it and upload it
again. The nightly entry below runs at 02:00 for this reason.

**The archive is private.** It holds the whole database (people, emails, the audit log) and every
equipment photo, so the script makes it readable by the user who runs it only (mode `0600`, in a
directory it creates as `0700`). A backup directory that already exists keeps its old mode: run
`chmod 700 backups` (or your `BACKUP_DIR`) once, and copy the archives off the machine as the same
user (or with `sudo`), since other accounts cannot read them.

With `MEDIA_BACKEND=gcs` the photos are in the bucket, which the script cannot see: the archive then
holds the database only, and the bucket needs its own protection (object versioning, or copies). On
Google Cloud these two scripts are not used at all: Cloud SQL's automated backups and point-in-time
recovery protect the database, and the Terraform module turns on versioning for the photo bucket
([`gcp/README.md`](gcp/README.md), section 9).

Schedule it, for example nightly at 02:00:

```
0 2 * * *  cd /srv/logistics-tracker && ./deploy/backup.sh >> backups/backup.log 2>&1
```

Copy the files off the machine as well. To restore (this **replaces all current data**: the database,
and the photo files, so photos added since the backup are removed; it requires `--yes`):

```sh
./deploy/restore.sh backups/logistics-20261212-020000.tar.gz --yes
```

It opens and checks the backup first and only then stops the API and worker, so a wrong or damaged
file changes nothing. It then restores the database, replaces the contents of the photo volume (the
files end up owned by the API's user, exactly as if it had written them) and starts everything again.
It unpacks the backup under `TMPDIR` (default `/tmp`), which needs room for it.

A database-only backup from before photos existed (`logistics-*.sql.gz`) is still accepted. It
restores the database and leaves the photo volume alone; afterwards run
`docker compose -f compose.prod.yaml exec api python manage.py prune_item_images --min-age-hours 0`
to remove files that no photo refers to. A backup made with `MEDIA_BACKEND=gcs` has no photos in it,
so restoring it also leaves them alone.

Test a restore on a spare machine before you need one.

## 5. Upgrading

```sh
git pull
docker compose -f compose.prod.yaml up -d --build
```

**The release that moves PostgreSQL from 17 to 18 needs a dump and a restore**: read "Moving from PostgreSQL 17 to 18" at the end
of this section before running the command above.

Migrations run automatically before the new API starts. The first upgrade that includes equipment
photos creates the `media` volume by itself; there is nothing to set up. Take a backup first if the
release notes mention a migration. To roll back, check out the previous version and run the same command; if a
migration changed the schema, restore the backup taken before the upgrade.

**A short window of failed writes.** The `migrate` step runs while the *old* `api` and `worker`
containers are still up. The release that added AI assistant access put a column on the audit log (`via`,
`NOT NULL`, with no default left in the database), so until the old containers are replaced, the old code
cannot write an audit entry and every request that changes something (nearly all of them) answers `500`.
It lasts as long as the rebuild and restart takes, usually seconds. To avoid it, stop the app first and
accept the downtime instead: `docker compose -f compose.prod.yaml stop api worker`, then run the upgrade
command. The same applies the other way round: starting the old image against the migrated database fails
the same way, so roll back by restoring the backup (above), not by switching the image alone.

Those migrations (`audit` 0002, and `accounts` 0002 for the person's theme, in the same way) are the
exception. From now on every migration must work under the release that is still serving (add first, remove
in a later release; a new `NOT NULL` column needs `db_default=`), and a test
(`backend/apps/core/tests/test_migration_safety.py`) refuses the ones that do not, so an upgrade after that
release should not meet this window. The rule is in `backend/AGENTS.md` ("Conventions to follow"). It matters more on Google Cloud,
where the `migrate` job always runs while the previous revision is serving and a rollback puts old code on the
new schema ([`gcp/README.md`](gcp/README.md), sections 2 and 3); nothing has been deployed there yet, so nobody
has met this window on it.

### Moving from PostgreSQL 17 to 18

The stack now runs `postgres:18-alpine` (Cloud SQL runs PostgreSQL 18 too, so what is tested is what is deployed).
A PostgreSQL 18 server **cannot open a PostgreSQL 17 data directory**, and the 18 image keeps its data in a
different place (`/var/lib/postgresql/18/docker`, with the `pgdata` volume mounted at `/var/lib/postgresql`
instead of `/var/lib/postgresql/data`). So moving an existing stack is a dump, a new database volume and a
restore, in this order, because `backup.sh` needs the old stack running:

```sh
./deploy/backup.sh                                  # 1. with the OLD stack still running; keep the file
tar -tzf backups/logistics-YYYYMMDD-HHMMSS.tar.gz   #    check it holds database.sql and media/
docker compose -f compose.prod.yaml down            # 2. stop it (no -v) ...
docker volume rm logistics-tracker-prod_pgdata      #    ... and remove only the old database volume
git pull
docker compose -f compose.prod.yaml up -d --build   # 3. PostgreSQL 18 starts empty and `migrate` builds the schema
./deploy/restore.sh backups/logistics-YYYYMMDD-HHMMSS.tar.gz --yes   # 4. put the data (and photos) back
```

The `media` volume is left alone by step 2 (and `restore.sh` refills it from the archive). If you pull and start
the new stack **without** removing the old `pgdata` volume, nothing is lost and nothing starts: the `db`
container exits at once with `Error: in 18+, these Docker images are configured to store database data in a
format which is compatible with 'pg_ctlcluster'...` and `there appears to be PostgreSQL data in: ...`. Run
`down`, take the backup with the previous version checked out, and begin again from step 1. A development stack
is simpler: `docker compose down -v` (which also removes the photos), then `docker compose up --build`.

## 6. Operations

```sh
docker compose -f compose.prod.yaml ps                  # what is running, and healthy?
docker compose -f compose.prod.yaml logs -f api worker  # follow logs
docker compose -f compose.prod.yaml restart worker
curl -fsS https://logistics.example.edu.sg/healthz      # {"status": "ok"}
```

The `worker` runs the scheduled jobs (loan and storage reminders, the weekly digest) and delivers
queued email. If reminders stop, check that it is running.

Settings that administrators can change without redeploying (usual loan length, reminder timing,
digest day, low-stock level) live under *Settings* in the app.

## 7. AI assistant access (MCP)

People can let an AI assistant (Claude Code, an editor such as VS Code or Cursor, or any program that
speaks the Model Context Protocol) look things up and carry out the loan and storage steps **as
themselves**. Each person either signs a Claude connector in (they paste `${PUBLIC_BASE_URL}/api/mcp` into
Claude, sign in on the tracker's consent screen and choose *Read only* or *Read and act*) or makes an *access
key* on their own **My profile** page and gives it to the assistant, which sends it in an `Authorization:
Bearer` header to the same address. The user guide is [`docs/mcp.md`](../docs/mcp.md); the design is in `backend/apps/mcp/AGENTS.md` ("The MCP endpoint").

**There is nothing to install or register.** It is part of the `api` service, so there is no extra
container, no Entra app registration and no Caddy route:

- Caddy already proxies `/api/*` to the API, passes the `Authorization` header through, and does not
  redirect `/api/mcp` or `/api/mcp/` (a redirect would turn the POST into a GET and drop the key). Caddy's
  1 MB request-body limit applies to it as to any route except the photo upload; the API also enforces 1 MiB.
- **Sign-in (OAuth) needs `PUBLIC_BASE_URL` to be right.** Every address in the discovery documents
  (`/.well-known/oauth-authorization-server` and `/.well-known/oauth-protected-resource`) is built from it,
  never from the request, so a wrong value, or `http` where people use `https`, makes every connector fail
  with an error that looks like an address mismatch. The consent screen is the app's own page
  (`/oauth/authorize`); the protocol endpoints are under `/api/oauth/`, so Caddy needs nothing for them.
  The two discovery documents are proxied to the API by `deploy/Caddyfile`. After a `401`, an OAuth client
  may also probe `/authorize`, `/token`, `/register` (and any path beneath those three, such as `/token/x`)
  and other `/.well-known/oauth-*` paths; the Caddyfile answers those with a plain `404` instead of the
  app's `index.html`. Leave both blocks in place if you edit the Caddyfile (it lists each of the three
  twice, `/token` and `/token/*`, because Caddy's `path` takes a bare path exactly). Registration is open
  by design (that is how a connector sets itself up) and is bounded: 60 a minute for the whole site, 5000
  clients, unused ones removed after 30 days. `MCP_ENABLED=false` switches the sign-in endpoints off with
  the rest.
- The key is checked by the API. Only a hash of it is stored, so a backup or a database dump holds no
  usable key.

### Settings

Both are in `.env`, are passed to the `api` service by `compose.prod.yaml`, and are documented in
`.env.example`:

| Variable | Default | What it does |
|---|---|---|
| `MCP_ENABLED` | `true` | `false` makes `/api/mcp` answer `404` to everyone, as if it were not there. Accepts `true`/`false`, `1`/`0`, `yes`/`no`, `on`/`off`; blank means the default. Anything else stops the API starting, rather than guessing. |
| `MCP_RATE_LIMIT_PER_MINUTE` | `120` | Requests each **person** may make a minute, all of their keys together (a batch counts one per message), so giving someone more keys does not give them more speed. Past it the API answers `429` with `Retry-After`. `0` turns the limit off. |

They are read when the API starts. After editing `.env`, run `docker compose -f compose.prod.yaml up -d`,
which recreates `api` with the new values. A plain `restart` keeps the old environment.

**The rate limit is a backstop, not a quota.** It is counted in each process's own memory, so:

- the image runs 3 gunicorn workers, and each counts separately, so a person can make about three times the
  limit;
- a restart forgets the counts;
- on Cloud Run (or any host with several instances) every instance has its own counts as well;
- it is a fixed one-minute window, so a burst of up to twice the limit is possible across a boundary.

That is enough to stop an assistant that is stuck in a loop. To make it exact, the Django `CACHES` setting
in `backend/config/settings.py` would have to point at a cache shared by all workers (Redis or
Memcached); nothing else would change, and there is no environment variable for it.

If that shared cache is ever unreachable, the limit **fails open**: requests are served without being
counted and the `api` log shows `MCP rate limit not applied, the cache is unavailable` (with the kind of
error), rather than every assistant call failing. Look for that line if a limit seems not to work.

### Cutting off a key

| Situation | What to do | Effect |
|---|---|---|
| The person still has the key, or can reach the app | They open **My profile** and choose **Revoke** (a key) or **Disconnect** (an assistant that signed in) | Immediate; that one key or connection only. |
| The person is not around, or you want every key and connection of theirs gone | Revoke and disconnect them from a shell (below) | Immediate; every working key and connection of that person. |
| Someone should lose all access for now | **Users**, edit the person, untick **Can sign in** | Immediate; all their keys and connections stop working and they cannot sign in. **Reversible**: ticking it again brings back every one that has not expired or been revoked. |
| Everything must stop | Set `MCP_ENABLED=false`, then `docker compose -f compose.prod.yaml up -d` | `/api/mcp` **and the OAuth endpoints** answer `404` to everyone. Keys and connections stay valid and work again when you set it back. The web app and the Profile page are unaffected. |

An administrator cannot revoke another person's key from the app: revoking is the owner's act, and
deactivating the person is the administrator's tool. For a key that has leaked, **revoke first**, because
a deactivated person's keys work again when they are reactivated:

```sh
docker compose -f compose.prod.yaml exec -T api python manage.py shell -c "
from apps.accounts import oauth, services
from apps.accounts.models import AccessToken, OAuthConnection
for token in AccessToken.objects.filter(user__email='person@example.com', revoked_at__isnull=True, connection__isnull=True):
    services.revoke_token(token, token.user)
    print('revoked key', token.pk, token.name)
for connection in OAuthConnection.objects.filter(user__email='person@example.com', revoked_at__isnull=True):
    oauth.disconnect(connection, connection.user)
    print('disconnected', connection.pk, connection.client.name)"
```

**A key has leaked and you have only the key** (a secret scanner flagged an `lt_pat_...` string in a
repository or a chat, say): the key's hash is what is stored, so look it up by hashing what you were
given. Run this in an interactive shell (no `-T`), so the key can be typed at a hidden prompt and is
not left on a command line, in an environment variable or in your shell history:

```sh
docker compose -f compose.prod.yaml exec api python manage.py shell
```

```python
from getpass import getpass
from apps.accounts import oauth, services, tokens
from apps.accounts.models import AccessToken

raw = getpass("Key: ").strip()                      # paste it; nothing is shown
token = AccessToken.objects.select_related("user").get(token_hash=tokens.hash_token(raw))
print(token.user.email, token.name, token.status)   # whose it is, and what it was called
services.revoke_token(token, token.user)
if token.connection_id:                             # a token that came from signing in: end the whole
    oauth.disconnect(token.connection, token.user)  # connection, or the assistant could refresh it
```

`get` raises `DoesNotExist` if no stored key matches (a mistyped or already deleted key). Then treat the
owner's account as exposed for the key's lifetime: its changes are in the audit log under the key's name
and prefix, but what it merely read is not recorded anywhere (see below), so you cannot show that nothing
was read.

Revoking is permanent and writes a `token.revoked` audit entry; because the service only lets an owner
revoke, the entry names the key's owner as the person who revoked it. Note in your own records that you did it.

### Seeing what a key did

Every **change** an assistant makes is in the **Audit log** (needs `audit.view`), with a "via MCP" marker,
the key's name and its first eight characters (`MCP: Laptop assistant (AbCd1234)`, the same characters the
key list on **My profile** shows after `lt_pat_`, so two keys with one name can be told apart); the search
box matches either.

**What a key only looked at is not recorded anywhere.** The read tools write nothing to the audit log, the
`api` log below holds only the tool's name, and a person's key list shows only *when* a key was last used
(at most once a minute). A refused or failed change is not in the audit log either, because it was rolled
back. So a clean audit log does not show that a leaked key read nothing: it could have listed every
loan with its contact names, emails and phone numbers. Revoke a key you doubt, and treat what its owner
could see as exposed.

The `api` log has one line for every tool call, such as `INFO apps.mcp.server: MCP tool call: tool=whoami
token=35 write=False error=False` (the number is the key's id), and never an argument, a result or a key.
Caddy writes no access log, and gunicorn's access log leaves the query string out, so a key put in a URL
by mistake is not recorded either.

**A key can act as fast as the rate limit allows**, and the limit is the same for reading and for changing
(120 a minute per person and per worker by default, so around 360 across the three workers, however many
keys the person holds; see above). A
stolen or steered *Read and act* key of a staff member could approve, reject or hand over every open
request, each with its emails, in a minute or two, and a member's key could send hundreds of loan requests
(each emails the Operations Support Committee). The note or reason on a decision is emailed to the loan's
contact word for word, and the contact's address is whatever the request named, so such a key can email
any text to any address from the union's own sender. Deactivating the person stops it at once; switching
off the endpoint (`MCP_ENABLED=false`) does too, once `api` has been recreated.

### After restoring a backup

Whether a key is valid is stored in the database, so a restore returns the keys as they were when the
backup was taken: a key revoked afterwards works again, and so does a person deactivated afterwards (if the
backup predates it). After a restore, look at **Users** and ask people to check **My profile**.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `docker compose` says a variable is missing | A required value in `.env` is unset; the message names it. |
| Sign-in loops back to the login page | `SECURE_COOKIES=true` but the site is served over plain HTTP, or `PUBLIC_BASE_URL` does not match the address in the browser. |
| "redirect URI mismatch" from Microsoft | The redirect URI in Entra differs from `${PUBLIC_BASE_URL}/api/auth/microsoft/callback`. |
| "Not invited" after signing in | The account's email is not under *Users*. Invite it. |
| Emails stay "waiting to send" | The `worker` is not running, or the transport is misconfigured; see *Email outbox* for the error. |
| 400 Bad Request on every page | `ALLOWED_HOSTS` does not include the hostname people use. |
| 403 on saving anything | `CSRF_TRUSTED_ORIGINS` (defaults to `PUBLIC_BASE_URL`) does not match the address in the browser. |
| Every photo upload fails with `413`, even small ones | A proxy in front of Caddy has a small body limit. Raise it to at least 12 MB for `POST /api/v1/items/<id>/images/`. |
| Uploading a photo fails with a server error, and `logs api` says `Permission denied` under `/data/media` | The media directory is not owned by uid 10001 (a bind mount or an older volume). `chown -R 10001:10001` it; see *Equipment photos*. |
| An assistant gets `401` from `/api/mcp` | The key is missing, mistyped, revoked, expired, or its owner is deactivated; the API deliberately does not say which. The person checks **My profile**, or makes a new key. |
| An assistant gets `404` from `/api/mcp` | The address is wrong (it must end `/api/mcp`), or `MCP_ENABLED` is `false` (section 7). |
| An assistant gets `403` from `/api/mcp` | The request carried an `Origin` that is neither `PUBLIC_BASE_URL` nor in `CSRF_TRUSTED_ORIGINS`. Desktop assistants send none; a browser-based one on another site is refused on purpose. |
| An assistant gets `429` from `/api/mcp` | Its owner went over `MCP_RATE_LIMIT_PER_MINUTE` (section 7; all of a person's keys share the one allowance, so another of their assistants may be using it). It should wait for `Retry-After`; if it is looping, stop it. |
| Changed `MCP_ENABLED` or `MCP_RATE_LIMIT_PER_MINUTE` and nothing happened | `docker compose restart` keeps the old environment. Run `docker compose -f compose.prod.yaml up -d`. |
