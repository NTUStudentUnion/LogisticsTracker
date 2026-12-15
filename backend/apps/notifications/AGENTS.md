# Notifications app (`backend/apps/notifications`)

Email, the outbox, the worker and its scheduled jobs. The conventions every backend app follows are in `backend/AGENTS.md`; running the worker on Google Cloud is in `deploy/gcp/AGENTS.md`.

## Notifications

Emails go through a PostgreSQL outbox (`EmailMessage`); the `worker` process (`run_worker`) delivers
them with retries and runs scheduled jobs. There is no Redis or Celery. Transports (`transports.py`,
chosen by `EMAIL_TRANSPORT`): `console` (logs the message) and `smtp` (any SMTP server: Mailpit in development,
Amazon SES on Google Cloud). The Microsoft Graph transport was removed on 15 Dec 2026; **with `DEBUG` off,
`settings.py` refuses to start for any other value** (`graph` included, with a message saying to use `smtp`), and
`transports.get_transport` refuses each message the same way in development. The SMTP connection's timeout is
20 seconds (`MAILERS` in settings): smtplib applies it to each blocking step (connecting, then each command),
so a server that hangs costs the worker up to 20 seconds at each step of one message. Dedupe keys stop a
reminder being queued twice.

**The banner travels inside the email.** Every email is one layout (`content.py` renders
`templates/notifications/email.{html,txt}`) that opens with a banner: the union's lockup, a divider and "LOGISTICS
TRACKER" on one line in lettering that matches the lockup's own "NTU STUDENTS' UNION" (Poppins Bold, capitals as
tall, the same spacing), white on a transparent background so that a mail program's dark mode can recolour the
header cell's brand blue behind it (`assets/email-banner.png`, 963 by 192, shown at 321 by 64, which a test holds at three
times the `<img>`'s size; drawn by `assets/make_banner.py`, which says how to run it again and prints the sizes to
copy; the owner chose this layout from three on 15 Dec 2026, and the site draws the same banner in
`frontend/src/components/BrandBanner.tsx`). The HTML names it `cid:logistics-tracker-banner`, and the SMTP transport puts the PNG beside
the HTML as a `multipart/related` part with that Content-ID (`transports._WithBanner`), only for a message whose
HTML names it, so mail queued before the banner existed goes out as it was. It is never loaded from the site: a
test message whose only reference to the site was the logo as an image went to Junk just as a link did, and an
embedded image is shown without the "download pictures" prompt. The banner is the union's proprietary mark, not
GPL (`assets/LICENSE.md`).

**Links in emails** (`EMAIL_LINKS`, default true; Terraform's `email_links`). The layout has the banner (linked to
the site), a button and a link to the notification settings. With `EMAIL_LINKS` false the layout links to nothing
on the site: the button becomes "View your loan: type logistics.ntusu.org into your browser" (the site's address
once, **with no path**, whatever page the action names), the settings link becomes the words "your notification
settings" with no address, and the banner is not a link (a `mailto:` link to the OSC address stays). NTU's tenant
dropped a loan approval that named `.../loans/1` and `.../settings/notifications` and delivered the same email
naming only `logistics.ntusu.org`; the reference in the email (`LN-00001`) is how the reader finds the record.
`written_address` drops the scheme and puts an invisible zero-width space before each dot of the host name, so
neither a mail filter nor a mail program takes it for an address. It exists because Microsoft 365 put every email
that linked to the newly created `logistics.ntusu.org` in Junk, or out of sight in NTU's tenant, while the same
email without the link reached the inbox (`deploy/gcp/README.md`, "Sending email"). It is a stopgap: switch it
back on once a test message with a link reaches an Outlook inbox. Events never put an address in a paragraph or a
note; the only addresses in an email are the action and the layout's own, which is what keeps the switch whole.

Users choose **categories** in *Settings > Email notifications*; account emails (invitations) are
transactional (`account.invited`) and cannot be switched off. A category with `required_permission` is only offered to
people holding it.

| Category | Default | Events |
|---|---|---|
| `loan_updates` | on | `loan.request_received`, `loan.approved`, `loan.rejected`, `loan.cancelled`, `loan.issued`, `loan.partly_returned`, `loan.returned` |
| `loan_reminders` | on | `loan.due_soon`, `loan.due_today`, `loan.overdue` |
| `storage_updates` | on | `storage.request_received`, `storage.approved`, `storage.rejected`, `storage.cancelled`, `storage.completed` |
| `storage_reminders` | on | `storage.removal_reminder` |
| `ops_requests` (`notifications.ops`) | on | `loan.requested`, `storage.requested`, `loan.cancelled_by_requester`, `storage.cancelled_by_requester` |
| `ops_alerts` (`notifications.ops`) | on | `stock.low`, `loan.return_problem` |
| `ops_digest` (`notifications.ops`) | on | `ops.digest` (weekly; skipped on a quiet week) |

**Telegram gets a copy of every one of these** (`apps/telegram/notify.py`, `backend/apps/telegram/AGENTS.md`, "Notifications on Telegram"): `service.send` hands the same content to `telegram.notify.mirror`, which queues a short summary for each recipient who linked Telegram and has not switched that category off *for Telegram* (a separate, per-category choice that defaults to on; transactional mail is not mirrored). The Telegram outbox (`TelegramMessage`) is delivered by the same worker pass, after the email; a failure there fails the run but never stops the email. There is no event or category of its own: add an event the way the next paragraphs say and it reaches Telegram too, **as a summary with only the rows on the whitelist** (`notify.SAFE_LABELS`): a new row label is left out of Telegram until someone adds it there on purpose.

Jobs: `loan-reminders`, `storage-reminders`, `ops-digest`, and the daily housekeeping jobs (below). Staff who record a loan or storage entry
on a committee's behalf are not emailed as the borrower; the contact and (if a member of the
committee) the requester are.

**How long mail is kept** (`apps/notifications/housekeeping.py`, the job `housekeeping-email`, daily). An outbox
row holds the whole email as it was sent (names, addresses and the reasons and notes people typed), so it is not
kept for ever. **Sent and cancelled mail is deleted 120 days after it was queued, failed mail 180 days after
(`DELIVERED_RETENTION`, `FAILED_RETENTION`); `pending` mail is never deleted, however old.** The *Email outbox*
page in the app (`settings.manage`) therefore shows at most the last four to six months. Delivered mail is kept
longer than the longest reminder window an administrator can set (90 days) on purpose: the `dedupe_key` of the
reminder that already went is what stops it being queued twice, so it must outlive the time in which the
reminder could be considered again. Failed mail is kept longer because it is the evidence when someone says
they never heard. The other daily housekeeping jobs are `housekeeping-sessions` (`apps/core/jobs.py`: expired
sessions), `housekeeping-oauth` (`apps/accounts/jobs.py`: see that app's `AGENTS.md`), `housekeeping-rate-limits`
(`apps/mcp/jobs.py`: request-limit counters untouched for a day, see `backend/apps/mcp/AGENTS.md`) and
`housekeeping-telegram` (`apps/telegram/jobs.py`: the Telegram outbox on the same 120 and 180 days, and expired codes,
confirmations, conversations and update ids, see `backend/apps/telegram/AGENTS.md`). They share
`apps.core.housekeeping.delete_in_batches`: **batches of 1,000 rows, at most 20 batches (20,000 rows) of one
kind per run**, the remainder goes at the next run, and the filter is applied again to each batch, so a job is
idempotent, never one huge `DELETE`, and safe to run again after a killed pass. Each runs inside the scheduler's
transaction like any job (above). **A new housekeeping job** goes in the app that owns the model, uses
`delete_in_batches`, and ships a test for each deletion and for each row that must survive.

**The worker command** (`run_worker`). `python manage.py run_worker` loops forever (what the Compose `worker`
service runs: a pass every `WORKER_POLL_SECONDS`, 15 by default); `--once` does one pass and exits (what the
Cloud Run `worker` job runs). A pass runs the due scheduled jobs, then delivers up to 50 due emails, and
always attempts both: a broken job does not stop the mail. **`--once` exits 1 when anything went wrong**, so a
Cloud Run job execution shows red: a scheduled job raised (named in the error), the scheduler step raised
(the database is unreachable, say) or the delivery step raised (a database error, or a transport that
crashed). It exits 0 for a pass that ran to the end and for one cut short by SIGTERM or SIGINT. A mail
server refusing a message is **not** a failed pass: it is recorded on the message and retried (see
Delivery), and a message that has failed for good only shows in the outbox and the ERROR log. The loop mode
logs a failed pass and carries on with the next. SIGTERM (Cloud Run, Compose and Kubernetes all send it,
Cloud Run about ten seconds before SIGKILL) sets a flag that is checked before each job and each message:
the pass finishes the one in hand (each is its own transaction), starts no more and exits. The command
puts the previous signal handlers back when it returns, so calling it in-process leaves nothing behind.

**Starting the worker when mail is queued** (`apps/notifications/trigger.py`, Cloud Run only). A job that Cloud
Scheduler starts every few minutes would make every email wait that long, so after a transaction that queued
mail commits, the web service asks the Cloud Run Admin API to run the worker job now (`POST
https://run.googleapis.com/v2/projects/P/locations/R/jobs/J:run`, `google.auth.default()` with the runtime
service account, which holds `roles/run.invoker` on that one job and so can start it but not change its
arguments), and the job sends the mail a few seconds later while the person carries on. `service.send()` calls
`trigger.start_worker_after_commit()` when it created at least one row. Rules: it is **off** unless
`WORKER_TRIGGER_JOB` holds the job's full name (`projects/P/locations/R/jobs/J`, checked at start-up; Terraform
sets it when `worker_on_demand` is true; development, Compose and the tests never call out); it runs
**after the commit** (`transaction.on_commit`, so the job finds the rows and a rolled-back request starts
nothing) and **synchronously** with a 2-second timeout (Cloud Run gives a request CPU only while it is being
served, so a background thread could be frozen before it called); it **never raises** (a failed call is logged
and the mail stays queued for the scheduled pass, which is why that pass stays as a safety net for retries,
the hourly reminders and the weekly digest); it is **throttled per process** (one start per 10 seconds, and
after a failure none for 60 seconds, so an API that is down costs a request a couple of seconds once a
minute at most); and **the worker never starts a worker** (`run_worker` calls `trigger.disable()` and puts it
back afterwards, because the reminders it queues are delivered by the same pass). Overlapping passes are
already safe (below); each one holds a database connection, which the connection budget's "jobs" and headroom
terms cover. `apps/notifications/tests/test_trigger.py` intercepts the HTTP call with `responses` and a token
that needs no refresh; **no test reaches Google, and nothing here has run against a real project.**

**Scheduled jobs and overlapping passes** (`apps/notifications/jobs.py`). On Cloud Run the worker is a job
that Cloud Scheduler starts every minute whether or not the last execution has finished, and Cloud Run
retries a task that fails, so two `run_worker --once` passes can be running together. Each job's `JobRun`
row is its lock. `_run_if_due` makes sure the row exists (its own step: two passes creating it at once
settle on one row through the unique name, which `get_or_create` inside the locking transaction cannot do
together with `skip_locked`), takes it with `SELECT ... FOR UPDATE SKIP LOCKED`, runs the job in a
savepoint, writes the new `last_run_at` and commits. Of two passes that find a job due exactly one runs it;
the other goes on to the next job instead of waiting (it is listed as `busy` in the `JobsReport` that
`run_due_jobs` returns), because a pass that waited would hold a database connection for as long as the job
takes, and a pile of them could use up the connections of a small Cloud SQL tier. A pass that starts after
the first has finished finds the job not due. A job that raises is rolled back, logged, listed in `failed`
and counts as having had its turn: it is tried again at its next interval, not on the next pass. Jobs must
still be idempotent, because a killed pass never writes `last_run_at` and the job then runs again: the
reminder jobs send with a `dedupe_key`, which is unique in the database.

**Delivery** (`service.deliver_one` / `deliver_pending`). One message at a time, in its own transaction:
the oldest due `pending` row is claimed with `FOR UPDATE SKIP LOCKED`, sent while the lock is held, and
its outcome committed. Passes that overlap therefore never send the same message twice and never wait
for one another: the later pass takes the next due message, or finds none (`test_overlap.py` proves it).
A transport signals "try again later" with `TransportError` (a refusal, a timeout, a missing setting):
the attempt is recorded, the next one is delayed (2, 4, 8, 16 then 32 minutes) and after the sixth
failure the row is left `failed` and logged at ERROR. Any **other** exception out of a
transport is a bug or a broken setup, but it is handled the same way: the attempt is recorded on the row
(`last_error` starts "Unexpected ValueError: ..."), the rest of the batch is still sent, and
`deliver_pending` ends by raising `DeliveryError` so the worker's pass shows as failed. (It used to roll the
message back and escape, which left the same message first in line on every pass and held up all the mail
behind it.) Delivery is **at-least-once**: if a process is killed after the mail server accepted a message
but before the commit, the row is still `pending` and goes out again. A repeat is the safe side of that
window; no design closes it for an external side effect.

**Assistants send the same emails as the web app.** The MCP write tools call the same services as the REST
views, so a request, approval, rejection, cancellation, hand-over, return or storage step queues exactly the
events above, to the same people, under the same categories and per-user preferences (the person whose key it
is counts as the actor). There is no event, category or preference for assistants, and nothing is emailed
when an access key is made or revoked. `tests/test_tools_loan_writes.py` and `test_tools_storage_writes.py`
compare the emails queued (event, recipient, category) by a step done through REST and through the tool.
`docs/mcp.md` tells people that the emails are real.

**To add an event:** build it in the app's `emails.py`, send with a category, add a test, and update
this table. **To add a category:** add it to `apps/notifications/catalog.py` (no migration; choices
are keyed by string) and this table.

## Testing

- Housekeeping (`test_housekeeping.py`, with `freezegun`): delivered, cancelled and failed mail go after their retention and not before, pending mail never goes, and a sent reminder outlives the longest reminder window.
- The worker (`apps/notifications/tests/`): the `registry` fixture (`conftest.py`) swaps in an empty job
  registry, so a test never runs the real jobs. `test_worker.py` covers `run_worker --once`: a job, the
  scheduler step or the delivery step failing each raise `CommandError` while the other step still runs, a
  refused message is not a failed pass, a crashing transport does not hold up the mail behind it, SIGTERM
  stops the pass after the job or message in hand and the signal handlers are restored, and (through a real
  subprocess, because `call_command` only raises) the process exits with status 1 when the database cannot
  be reached. `test_overlap.py` runs overlapping passes **for real** (threads, one
  database connection each, PostgreSQL, `django_db(transaction=True)`; `together(n, work)` starts them at the
  same moment, `Background` is one thread whose error and "still stuck after 20 s" fail the test) because the
  property is about row locks, which a mock cannot show. It was checked by mutation: removing the lock from
  `deliver_one` fails all three email tests, and using a blocking `select_for_update()` (no `skip_locked`)
  fails the two "does not wait" tests only. The job tests were checked the same way: no lock in
  `_run_if_due` fails all four, a blocking lock fails the "skips instead of waiting" test only, and a
  `get_or_create` inside the locking transaction fails all four with an `IntegrityError`.
