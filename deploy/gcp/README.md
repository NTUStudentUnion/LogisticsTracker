# Running LogisticsTracker on Google Cloud

The operations guide for the Google Cloud deployment: how to set it up the first time, how a release works,
how to roll back, look at logs, run a one-off command, get back in when nobody can sign in, restore from a
backup and tear it all down. This is the only way the application is deployed: Docker Compose (`compose.yaml`)
is for development only.

Where the other documents sit:

| Document | What it is for |
|---|---|
| This file | Operating the deployment: first set-up, releases, rollbacks, restores, break-glass, teardown. |
| [`terraform/README.md`](terraform/README.md) | The Terraform module: every input and output, who may do what, the database and photo details. This guide refers to it rather than repeating it. |
| [`AGENTS.md`](AGENTS.md) | The engineering record of the deployment: what the code guarantees, the CI jobs and the gotchas. [`../../docs/decisions.md`](../../docs/decisions.md) says why it was built this way. |

**Read "What has not been verified" (the last section) before you rely on any of this.** The Terraform module,
the pipeline and every Google command below have been checked as far as they can be without a Google Cloud
project, and nothing has been applied to one.

## What you get

```
people ──► Cloud Run service (one container: Django serves the API and the built web app)
               ├──► Cloud SQL for PostgreSQL        (through Cloud Run's built-in connector)
               ├──► Cloud Storage bucket            (equipment photos, private)
               └──► Secret Manager                  (SECRET_KEY, the database password, the Microsoft sign-in certificate, the SMTP password,
                                                      and the Telegram bot's six: gateway secret and webhook secret, each with its previous value, login secret, bot token)

Cloud Scheduler (every minute, or a slower safety net) ──► Cloud Run job "worker"  (one pass: reminders, the digest, sending email and Telegram messages)
the web service, when it queues an email (`worker_on_demand`) ──► the same worker job, at once
Cloud Run job "migrate"            (run by the pipeline before every release)
GitHub Actions ──► Workload Identity Federation ──► deploy account ──► Artifact Registry, the service and the jobs

Telegram, option A (section 16) ──► the bot on Telegram Serverless (telegram-bot/, runs on Telegram's own infrastructure) ──► POST /api/telegram/gateway on the web service
Telegram, option B (section 17) ──► POST /api/telegram/webhook on the web service, which answers through Telegram's Bot API (it then holds the bot token)
the worker job ──► Telegram's Bot API   (notifications, with the bot token; the worker always holds it, the web service only in option B)
```

There is one application image. The service, the `migrate` job and the `worker` job all run it; the jobs only
override the command. Everything is named from one setting, `name` (default `logistics-tracker`), so with the
defaults the service is `logistics-tracker`, the jobs `logistics-tracker-migrate` and `logistics-tracker-worker`,
the database instance `logistics-tracker-db` (`database_instance_name` gives it a name of its own) and the secrets `logistics-tracker-secret-key`,
`logistics-tracker-database-password`, `logistics-tracker-microsoft-client-certificate`, `logistics-tracker-smtp-password` and
the six of the Telegram bot (`logistics-tracker-telegram-gateway-secret`, `...-gateway-secret-previous`, `...-webhook-secret`, `...-webhook-secret-previous`, `...-oidc-client-secret` and `...-bot-token`).

**Who owns what.** It matters, because the two halves must not undo each other:

| Owner | What | Changed by |
|---|---|---|
| Terraform | How things run: memory, CPU, instance counts, environment variables, secrets, the database, the bucket, the accounts and their roles, the schedule. | `terraform apply`, by a person. |
| The deploy pipeline | Which image runs, and which revision takes traffic. | A push to `main` (the Deploy workflow), or you, to roll back. |

Terraform ignores the image and the traffic, so an apply never reverts a deploy or a rollback; the pipeline
changes nothing else, so a deploy never reverts a setting. The one consequence to remember: a setting changed with
Terraform makes a new revision that takes **no traffic** until the Deploy workflow next runs (traffic is pinned to
a named revision). After changing the service's settings, run the Deploy workflow.

## Commands in this guide

The commands assume these four shell variables, set once in the shell you work in. Use the same values you give
Terraform (`project_id`, `region`, `name`, and `database_instance_name`, which is `NAME-db` unless you set it):

```sh
PROJECT_ID=your-project-id
REGION=asia-southeast1
NAME=logistics-tracker
DB_INSTANCE=$NAME-db        # the Cloud SQL instance: Terraform's database_instance_name, if you set one
```

`OWNER/REPO` stands for the GitHub repository (`github_repository`), written without any real name. Commands are
for a POSIX shell (Linux, macOS, Git Bash, Cloud Shell). They were checked against `gcloud` 595.0.0: every flag
used here exists in that version's `--help`, and nothing was run against a real project.

## 1. First deployment

### What you need

- A Google Cloud project that holds only this application, with billing linked. (The web service's and the
  jobs' accounts hold `roles/cloudsql.client` on the whole project, which is why the project should be its own.)
- On your machine: `gcloud` (signed in as someone who may create all of this; on a project of its own, Owner is
  the usual shortcut), Terraform 1.9 or newer (the module is checked with the version pinned in `.github/ci-tools/Dockerfile`), and `git`. `gh` (GitHub's
  command-line tool) is optional and saves some clicking.
- Administrator rights on the GitHub repository (to set variables and, if you want them, environment rules) and an
  Entra ID administrator (to create the app registration; section 1.5).
- The repository on GitHub with its default branch `main`. Nothing deploys from a pull request, another branch or
  a fork.

### The order, and why

The order matters. Doing it as listed means nothing is created twice, nothing fails for a reason you could not have
known, and nobody can sign in to a half-built site:

1. Bootstrap the project and a place for Terraform's state.
2. `terraform apply` with a placeholder image. This creates everything and prints the addresses you need next.
3. Give GitHub the repository variables Terraform printed.
4. Register the sign-in address with Microsoft, put the sign-in certificate's key into Secret Manager and the
   certificate on the app registration.
5. `terraform apply` again with the Microsoft settings and the first administrator's email. The email has to be in
   place **before** the first deploy, because the `migrate` job reads it when it creates the first administrator.
6. Run the Deploy workflow. The first real image is built, migrated, tested and put live.
7. Sign in as the first administrator.
8. Optionally, set up the Telegram bot (section 16, on Telegram Serverless, or section 17, a webhook straight to the
   site: pick one). It needs a site that already works, so it comes last.

### 1.1 Bootstrap

Two things cannot be made by the module, because Terraform needs them before it can start. Do both once, by hand.

```sh
gcloud auth login
gcloud config set project "$PROJECT_ID"
gcloud auth application-default login        # the credentials Terraform uses

# (a new project) create it, then link billing; or do both in the console
# gcloud projects create "$PROJECT_ID"
# gcloud billing projects link "$PROJECT_ID" --billing-account=BILLING_ACCOUNT_ID

# 1. The APIs Terraform needs in order to enable the others and to read the project
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com \
  iam.googleapis.com --project "$PROJECT_ID"

# 2. A bucket for Terraform's state: private, and versioned so an old state can be recovered
gcloud storage buckets create "gs://$PROJECT_ID-tfstate" --project "$PROJECT_ID" --location "$REGION" \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$PROJECT_ID-tfstate" --versioning
```

**The state holds secrets.** The generated `SECRET_KEY` and the database password are in it in plain text. Keep the
state bucket private, versioned and readable only by the people who run Terraform; never put it in the photo bucket.

### 1.2 First apply

```sh
cd deploy/gcp/terraform                               # the Terraform commands in sections 1.2 to 1.5 run here
cp terraform.tfvars.example terraform.tfvars         # git ignores it
$EDITOR terraform.tfvars                              # project_id, github_repository, github_repository_id, smtp_host
terraform init -backend-config="bucket=$PROJECT_ID-tfstate" -backend-config="prefix=$NAME"
terraform plan
terraform apply
```

`github_repository` is `OWNER/REPO`. Set `github_repository_id` as well; the example file has the line, with a
placeholder that stops the plan until you replace it. It is the repository's numeric ID:

```sh
gh api repos/OWNER/REPO --jq .id          # digits, for example 123456789
```

A name can be reused (if the repository is ever renamed or deleted, someone else can create one with the old name,
push to its own `main` and name the `production` environment, and so satisfy the rest of the Workload Identity
condition), but the number cannot. It is optional, so that the bootstrap does not depend on the repository
existing, and **a plan prints a warning every time until it is set**. `smtp_host` (the SMTP server, for Amazon SES
`email-smtp.REGION.amazonaws.com`) is the third required input: all email goes through SMTP. Every other input has a default; `terraform/README.md` lists them, and the ones you are most likely
to change are `region`, `database_tier`, `min_instances` and `max_instances`. **Read the plan's warning about the
default database tier** (`db-f1-micro` is a shared-core machine with 25 connections that is not covered by the Cloud SQL service
level agreement; section 10). The service's own defaults (1 worker x 2 threads, 3 instances) are sized for it.

Expect the first apply to take a while: creating the Cloud SQL instance alone takes several minutes, and there is a
deliberate 60-second pause after the web and jobs accounts' grants. When it finishes:

- The service and both jobs exist and run Google's "hello" container (`placeholder_image`). The service's address
  shows Google's placeholder page until the first deploy replaces it.
- **Cloud Scheduler starts the worker job every minute, and every execution fails until the first deploy**,
  because the placeholder image cannot run it. That is expected and harmless. (To avoid the noise set
  `worker_schedule_enabled = false` for this first apply and back to `true` after the first deploy; the default is
  `true` because forgetting to turn it back on would mean no email is ever sent.)
- Nobody can sign in yet: Microsoft is not set up.

Keep the output close:

```sh
terraform output -raw github_repository_variables     # step 1.3
terraform output -raw microsoft_redirect_uri          # step 1.4
terraform output public_base_url                      # the address people use; the one to open and to smoke-test
terraform output service_url                          # what Cloud Run reports; not guaranteed to be in ALLOWED_HOSTS
```

### 1.3 The GitHub repository variables

The Deploy workflow reads nine **repository variables** (Settings, Secrets and variables, Actions, Variables tab).
They are variables, not secrets: none is a credential. Terraform prints them all, one `NAME=value` per line:

```sh
VARS=$(mktemp) && terraform output -raw github_repository_variables > "$VARS" \
  && gh variable set --env-file "$VARS" -R OWNER/REPO; rm -f "$VARS"
```

(or paste the lines into the web page one by one; the `mktemp` line suits Linux, macOS and Cloud Shell, and a
native Windows `gh` cannot read a Git Bash `/tmp` path). They must be **repository** variables, not environment
variables: the workflow's `if:` conditions read them before any environment is chosen.

| Variable | What it is | Used for |
|---|---|---|
| `GCP_PROJECT_ID` | The project ID. | Everything. **While it is unset the deploy job is skipped**, not failed, and the run's summary says why. |
| `GCP_REGION` | The region of Cloud Run and Artifact Registry. | `gcloud` calls and the image address. |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | The full name of the Workload Identity provider (`projects/NUMBER/locations/global/workloadIdentityPools/github/providers/github-actions`). | How GitHub proves who it is to Google. |
| `GCP_SERVICE_ACCOUNT` | The deploy service account's email (`NAME-deploy@PROJECT_ID.iam.gserviceaccount.com`). | The account the workflow acts as. |
| `GCP_ARTIFACT_REPOSITORY` | The Artifact Registry repository's ID (not its path): equal to `name`. | The image is `REGION-docker.pkg.dev/PROJECT_ID/GCP_ARTIFACT_REPOSITORY/app:COMMIT_SHA`. |
| `GCP_SERVICE` | The Cloud Run service's name. | What the release script updates. |
| `GCP_MIGRATE_JOB` | The migrate job's name. | Run before every release. |
| `GCP_WORKER_JOB` | The worker job's name. | Pointed at the new image last. |
| `GCP_CANDIDATE_TAG` | The traffic tag the new revision gets for its smoke test (default `candidate`). | Must equal Terraform's `candidate_tag` (a local in `settings.tf`): the tag's address is in `ALLOWED_HOSTS`, and Django answers any other host name with `400`. |

Then, optionally, protect the deploy. The workflow's deploy job declares the environment `production`, and the
Workload Identity provider only accepts a token from a job that does. GitHub creates the environment on the first
run if it does not exist; create it first (Settings, Environments) if you want **required reviewers** on it, so a
person has to approve each deploy, or a rule that only `main` may deploy to it. Also protect `main` itself with
required reviews and the CI checks (section 11 says why this is the real gate).

With required reviewers on, a deploy that a repository administrator started (they pushed to `main`, or merged the
pull request) is approved automatically by the workflow's *Approve the deployment (administrator)* job; anyone
else's waits for a reviewer. The job needs a repository secret, `DEPLOY_APPROVER_TOKEN`: a fine-grained personal
access token of an administrator who is one of the required reviewers, for this repository only, with *Actions:
read* and *Deployments: read and write*. The environment must not have *Prevent self-review* on. Without the secret
every deploy waits for a manual approval, as it would without the job. The approval is still recorded on the run,
and the deploy job still declares `production`, so Google's check is unchanged.

### 1.4 Microsoft sign-in

Sign-in uses one Entra app registration. (It is for signing people in only: email does not go through Microsoft,
see "Sending email" below.) Create it in the Entra admin centre (Identity > Applications > App registrations > New registration).

1. **Register the app.** Supported account types: *single tenant* (this directory only). Copy the *Directory
   (tenant) ID* into `microsoft_tenant_id` and the *Application (client) ID* into `microsoft_client_id` (section
   1.5). `microsoft_tenant_id` must name your own directory: the site refuses to start if it is `common`,
   `organizations` or `consumers`, and a sign-in whose token comes from any other tenant is refused
   (`wrong_tenant`). That matters because sign-in finds the invitation by the email claims in the token, and
   only your own directory's administrators control those: in a multi-tenant setup anyone could create a tenant
   of their own, give an account the address of a pending invitation (the first administrator's, say) and sign
   in as them.

   **People from another directory too.** If accounts from a second directory you trust must sign in, set the
   supported account types to *Multiple Entra ID tenants* with *Allow only certain tenants*, listing your own
   directory and theirs, and put their directory (tenant) IDs in `microsoft_extra_tenant_ids` (IDs only;
   `microsoft_tenant_id` stays your own ID). Sign-in then starts at Microsoft's `organizations` endpoint and the
   site accepts a token only from those directories. Invite people from another directory **by their sign-in
   name**: for them the site never matches an invitation by mailbox address, because that directory's
   administrators could type any address there, a pending invitee's of yours included.
2. **Register the redirect URI.** On the app registration, Authentication, add a **Web** platform with the exact
   value of `terraform output -raw microsoft_redirect_uri` (the public address plus `/api/auth/microsoft/callback`).
   Microsoft refuses sign-in from an address that is not listed. Register it again if `public_base_url` or
   `custom_domain` ever changes.
3. **API permissions.** `User.Read` (delegated) is there by default and is all that sign-in needs.
4. **Make a certificate, and put it into Secret Manager.** The application proves itself to Microsoft with a
   certificate, never a client secret: a secret expires within two years, a certificate on the date it says, so a
   self-signed one made for 100 years outlives the deployment. (Entra refuses an end date of 31 Dec 9999 with "Key
   credential end date is invalid".) Make the key and the certificate outside the repository:

   ```sh
   openssl req -x509 -newkey rsa:3072 -nodes -subj "/CN=Logistics Tracker sign-in" \
     -days 36500 -keyout sign-in-key.pem -out sign-in-certificate.pem
   cat sign-in-key.pem sign-in-certificate.pem > ms-client-certificate.pem
   gcloud secrets versions add "$NAME-microsoft-client-certificate" --data-file=ms-client-certificate.pem \
     --project "$PROJECT_ID"
   rm sign-in-key.pem ms-client-certificate.pem      # the private key now lives only in Secret Manager
   ```

   The secret holds the private key (unencrypted) and its certificate as one PEM text; it never goes into
   Terraform, its state or git. A value the application cannot use (the placeholder, a key that does not belong to
   the certificate, an encrypted key) leaves Microsoft sign-in off, with a warning in the log, rather than failing.
5. **Upload the certificate (not the key) to the app registration**: Certificates & secrets, Certificates, Upload
   certificate, `sign-in-certificate.pem`. Entra shows its thumbprint and end date; nothing needs copying back.
   If your directory's app management policy limits how long a credential may last, the upload is refused: make
   one within the limit (`-days`), and put its end date in a calendar, because sign-in stops on that day. Delete any client secret the registration still has.

Sign-in is **invite-only**: someone who authenticates with Microsoft but has not been invited is turned away.
People are invited under *Users* in the application (section 1.7).

**Sending email.** All email goes through SMTP (`EMAIL_TRANSPORT=smtp`, which Terraform sets); the owner's
deployment uses Amazon SES's SMTP interface, from `logistics@ntusu.org`. It needs three Terraform inputs, none of
them secret, and one secret (`terraform/README.md` describes each):

1. `smtp_host`: `email-smtp.REGION.amazonaws.com`, in the AWS region where the sender is verified. It has no default
   and is needed from the first apply.
2. `email_from_address`: an address on a domain or address that SES has verified.
3. `smtp_username`: the access key ID of the IAM user made for sending. Its password goes into the secret
   `NAME-smtp-password` (SES's SMTP password is *derived* from that user's secret access key, not the key itself):

   ```sh
   printf '%s' 'THE-SMTP-PASSWORD' | gcloud secrets versions add "$NAME-smtp-password" --data-file=- --project "$PROJECT_ID"
   ```

   Then set `smtp_secret_placeholder = false` and apply, for the same reason as `microsoft_certificate_placeholder`
   below. Until the real password is in, the SMTP server refuses every message, and a message is marked failed for
   good after six refusals.

**Make the mail authenticate, or it lands in junk.** SES accepts a message and the recipient's server can still file
it as junk or quarantine it: the first invitation of the owner's deployment reached a Microsoft 365 mailbox (NTU's)
that way, sent before DKIM was active and with SES's own `amazonses.com` as the envelope sender. A domain sends
well when all three of these pass, which the owner's `ntusu.org` was set up to do on 15 Dec 2026 (all in Route 53
and SES, nothing in Terraform):

- **DKIM**: Easy DKIM on the SES domain identity, its three `_domainkey` CNAME records published, and the
  identity's DKIM status `SUCCESS` (`aws sesv2 get-email-identity --email-identity DOMAIN`).
- **SPF, aligned**: a custom MAIL FROM subdomain (`bounce.DOMAIN`, with `MX 10
  feedback-smtp.REGION.amazonses.com` and `TXT "v=spf1 include:amazonses.com ~all"`), set with `aws sesv2
  put-email-identity-mail-from-attributes ... --behavior-on-mx-failure USE_DEFAULT_VALUE`, so that SPF passes for
  the sender's own domain and not for `amazonses.com`.
- **DMARC**: `_dmarc.DOMAIN TXT "v=DMARC1; p=reject; sp=reject; adkim=r; aspf=r; rua=mailto:reports@dmarc.DOMAIN"`,
  and `v=spf1 -all` on the domain itself (beside any verification records), because nothing sends with the bare
  domain as its envelope sender. The reports go to an SES receiving rule (`dmarc.DOMAIN` has `MX 10
  inbound-smtp.REGION.amazonaws.com`) that stores them in a private S3 bucket, kept for a year. Enforce only once
  every sender of the domain goes through SES with its DKIM, or receivers refuse its mail. For `ntusu.org` that was
  the case on 15 Dec 2026: the only other sender, the SU IT Committee's backend, uses the same SES identity (as
  `do-not-reply@ntusu.org`), and its leaked key had been revoked. With no inventory of senders, start with `p=none`
  and read the reports for two to four weeks first.

A message's verdicts can be read from a copy sent to an SES-received address: the stored message carries an
`Authentication-Results` header (`spf=pass`, `dkim=pass header.i=@DOMAIN`, `dmarc=pass`).

**What the recipient's server said** is recorded once the identity has a default configuration set whose event
destination is EventBridge, with a rule (`source: aws.ses`) that writes to a CloudWatch Logs group: each message
then logs `Email Sent`, and `Email Delivered` with the receiving server's reply (`250 ... Queued mail for delivery`
from Microsoft 365) or `Email Bounced` with the reason. The owner's account has this as configuration set
`ntusu-org-events` and log group `/aws/events/ses-ntusu-org` (90 days). **A configuration set is a resource the
sending user must be allowed to use**: once one is the identity's default, a policy that grants
`ses:SendRawEmail` on the identity alone fails every message with `554 Access denied ... on resource
...:configuration-set/NAME`, which the outbox records as a failed attempt. Grant both ARNs.

**Accepted is not delivered.** `Email Delivered` means the recipient's server took the message; a Microsoft 365
tenant can still put it in Junk Email or quarantine. Invitations to NTU (`e.ntu.edu.sg`) were accepted and never
reached the inbox (15 Dec 2026): a message that asks people to sign in with their Microsoft account, from a domain
with no history, is what Microsoft's phishing filter looks for, and a message it quarantines as high-confidence
phishing is shown neither to the recipient nor in Junk. Only the tenant's administrators can see and release it
(message trace by recipient or by the `InternalId` in the `250` reply) and allow the sender (Tenant Allow/Block
List, for `ntusu.org`).

What triggers it was isolated the same day with test messages to an Outlook.com mailbox, which got the invitation
with `X-MS-Exchange-Organization-SCL: 9` while SPF, DKIM, DMARC and composite authentication all passed (and
mail-tester scored it 10/10). A plain note from the same sender reached the inbox; the same note with
`https://logistics.ntusu.org` in it went to Junk, and the invitation's HTML with the link removed reached the inbox.
So it is **the link to the site's own address**: a host name a day old whose page shows only a logo and "Sign in
with Microsoft", which is how a phishing site looks to a scanner, and no wording change fixes that. It is cured by
reputation, not by the sender: recipients marking the mail "Not junk", Microsoft being told it is a false positive,
and for a tenant (NTU) its administrators submitting it as a false positive in Microsoft Defender and allowing both
the URL (`logistics.ntusu.org/*`) and the sender (`ntusu.org`) in the Tenant Allow/Block List.

**Until then, `email_links = false`** (apply, then deploy; it reaches the service and the jobs as `EMAIL_LINKS`)
makes every email write the site's address out as text instead of linking it (`backend/apps/notifications/AGENTS.md`,
"Links in emails"). The same day's test with the address written out that way reached the Outlook inbox; one that
also showed the logo as an image loaded from the site went to Junk, which is why the email banner is embedded in
the message instead of loaded from anywhere. To find out whether links are safe again, send yourself a
message with the address as a link (`aws sesv2 send-email` to an Outlook.com mailbox) and look where it lands;
when it reaches the inbox, set `email_links = true`, apply and deploy.

**NTU's tenant judges the wording too.** With links off and the banner embedded, NTU still dropped the invitation
that Outlook.com delivered. Test messages sent straight to an NTU mailbox (`aws sesv2 send-email`, one change
each) found the cause: plain notes from `logistics@ntusu.org` arrived, also with the site's address written out;
"Sign in with your Microsoft account" alone sent one to Junk; and with "You have been invited" and a "Sign in"
button as well, nothing arrived at all. So no email asks people to sign in or mentions Microsoft
(`backend/apps/accounts/emails.py`). The other emails then failed too, and one loan approval narrowed it down: it
was dropped while it named `logistics.ntusu.org/loans/1` and `.../settings/notifications`, and delivered once it
named only `logistics.ntusu.org`. So with links off an email names the site once, with no path. Bursts are not
the cause (the same emails three minutes apart failed alike). Test a new kind of email on an NTU mailbox the same
way before relying on it, a few at a time: every message NTU's filter drops counts against the sender for a while
(after about sixty test messages in an hour, emails that had arrived stopped arriving).

(The application used to be able to send through Microsoft Graph as well; that was removed on 15 Dec 2026. **If you
granted the app registration the `Mail.Send` application permission for it, remove that permission** (API
permissions on the app registration), and any Exchange Online application access policy made for it: nothing uses
them any more, and `Mail.Send` as an application permission can send as any mailbox in the tenant.)

Whatever goes wrong with email, *Email outbox* in the application (administrators) shows every message, its status
and its last error, and lets an administrator retry it. A mail server that hangs costs the worker up to 20 seconds
at each step of one message's delivery (the SMTP connection's timeout), which the worker job's 5-minute limit
bounds. Mail that went out (or was cancelled) is deleted from the outbox 120 days after it was queued and mail
that failed for good after 180 days, by a daily job in the worker; mail still waiting is never deleted. Expired
sessions and expired OAuth codes and tokens are cleared by the same worker, once a day.

### 1.5 Second apply: Microsoft and the first administrator

Add to `terraform.tfvars`:

```hcl
microsoft_tenant_id               = "DIRECTORY-TENANT-ID"
microsoft_extra_tenant_ids        = []                           # other directories' tenant IDs, only if they sign in too
microsoft_client_id               = "APPLICATION-CLIENT-ID"
email_from_address                = "logistics@your-domain"     # an address the SMTP service may send as (SES: a verified one)
smtp_username                     = "AKIAEXAMPLEEXAMPLE"        # and its password in the NAME-smtp-password secret (above)
initial_admin_email               = "first.admin@your-domain"   # who may sign in first
microsoft_certificate_placeholder = false                        # only now that the real certificate is in its secret
smtp_secret_placeholder           = false                        # only now that the real SMTP password is in its secret
```

then `terraform apply`. About the last line: Cloud Run cannot start a revision whose secret has no versions, so
Terraform stored a harmless placeholder as version 1. Now that the real value is version 2, setting this to `false`
removes the placeholder so Terraform can never put it back as the newest version. **Never set it to `false` before
the real value exists.**

The environment change creates a new revision of the placeholder service, which is fine: nothing has been deployed
yet, so nothing is pinned.

### 1.6 First deploy

Run the Deploy workflow: push any commit to `main`, or Actions, Deploy, *Run workflow* on `main`, or
`gh workflow run deploy.yml --ref main -R OWNER/REPO`. It runs CI, builds the image, pushes it to Artifact
Registry, then runs the release described in section 2. This is the first time the `migrate` job really runs: it
applies the migrations, adds the default roles and lists, and invites `initial_admin_email` as the first
administrator. When it finishes, the application's address (the *Deploy to Google Cloud* job's environment link, or
`terraform output public_base_url`) shows the application, and the worker job's executions start to succeed.

### 1.7 Sign in

Open the address and choose *Sign in with Microsoft* with the account named in `initial_admin_email`. Then invite
everyone else under *Users* and give them roles and committees. `initial_admin_email` only matters while no
administrator exists. Check that things work:

```sh
ROOT=$(git rev-parse --show-toplevel)       # the clone's root, so this works from any directory inside it
sh "$ROOT/deploy/gcp/smoke.sh" "$(terraform -chdir="$ROOT/deploy/gcp/terraform" output -raw public_base_url)"    # 9 checks
gcloud run jobs executions list --job "$NAME-worker" --region "$REGION" --limit 5    # recent ones should be succeeded
```

The smoke test is given `public_base_url`, the address the application is told is its own, because Django answers
any other host name with a `400` and so fails the test: `terraform output service_url` is the address Cloud Run
reports, which is not guaranteed to be one of the names in `ALLOWED_HOSTS`. If you set `custom_domain` and its DNS
records are not in place yet, that address does not answer yet; use the project-number address instead:
`https://$NAME-$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)').$REGION.run.app`.

Then use the app to make something that sends an email, and look at *Email outbox* (administrators): a message
that went out is `sent`, one that did not shows its last error.

## 2. Releasing

**Every push to `main` is tested and deployed.** The Deploy workflow (`.github/workflows/deploy.yml`) calls the CI
workflow, and when CI passes it builds the image, tags it with the full commit SHA, pushes it, and runs
`deploy/gcp/release.sh IMAGE`. A push that changes only Markdown files, `docs/` or the Dependabot file starts
nothing at all, and one that changes only `telegram-bot/` starts only the bot's own workflow (section 16). One deploy runs at a time and a running one is never cancelled (a half-cancelled migration or
traffic move is the dangerous case); a newer push waits its turn.

**If you cancel a run by hand**, avoid doing it during the migrations or the traffic move. `release.sh` handles a
cancel (SIGINT then SIGTERM) as an ordinary stop: until the live address has passed its smoke test it puts traffic
back on the revision that served before, so a revision that was never checked is not left serving, and after that
check it leaves the new revision serving (the worker job may then still run the previous image: run the workflow
again). The job summary says which happened. What a cancel cannot do is run anything if the runner kills the process
outright (SIGKILL, or the job's timeout): after a run that was killed, look at where traffic is
(`gcloud run services describe "$NAME" --region "$REGION" --format='yaml(status.traffic)'`) before anything else.
How GitHub's runner delivers a cancel to this script has not been observed ("What has not been verified", at the end).

`release.sh` is the whole release, in order, and each step says what a failure leaves behind:

| Step | If it fails |
|---|---|
| 1. Read which revisions serve traffic now. | Nothing was changed. |
| 2. Run the `migrate` job on the new image, and wait. | No new revision exists; the previous one keeps serving. Migrations that ran stay applied, which is safe because every migration is written to work under the previous release (`../../backend/AGENTS.md`, "Conventions to follow"). |
| 3. Create the new revision with **no traffic** and a tag (`candidate`). | The previous revision keeps serving. |
| 4. Smoke-test the candidate at its tag's address (`smoke.sh`, 9 checks). | Traffic never moved. The candidate stays tagged and untouched, so you can look at it. |
| 5. Move 100% of the traffic to it. | The script puts traffic back on the previous revision. |
| 6. Smoke-test the live address. | **Traffic is moved back to the previous revision automatically.** |
| 7. Point the worker job at the new image. | The new revision already serves; only the worker lags until the next deploy, and the run is red so you notice. |

The run's summary page lists the image, the revision, the live address and what happened to traffic. The previous
revision therefore keeps serving unless the new one passed its tests at both addresses.

**Run it again** with `gh workflow run deploy.yml --ref main -R OWNER/REPO` (or *Run workflow* on `main`), which
deploys the newest commit. *Re-run* on an old run deploys **that run's commit**, because the image is built from
it: use it only for the latest run, and to go back use section 3.

**Changing a Terraform setting.** Edit `terraform.tfvars` (or, for a setting that is not an input, the value in
`terraform/settings.tf`: the backup window, the cleanup policy, the timeouts and the like, which `terraform/README.md`
calls "Fixed settings"), `terraform plan`, `terraform apply`, then run the Deploy
workflow, so that a revision carrying the new setting takes traffic (a deploy makes its new revision from the
service's current settings, which include Terraform's change; see "What has not been verified"). A change to the
database, the bucket or the accounts needs no deploy. Never change a service's memory or environment with `gcloud`:
Terraform would revert it at its next apply.

**Deploying by hand**, if GitHub is unavailable. It does the same as the workflow, from your machine, as an account
that may update the service and the jobs (Owner on the project will do). It needs Docker, `gcloud`, `jq` and
`curl`:

```sh
gcloud auth configure-docker "$REGION-docker.pkg.dev"
IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$NAME/app:$(git rev-parse HEAD)"     # GCP_ARTIFACT_REPOSITORY is $NAME
docker build -f deploy/gcp/Dockerfile -t "$IMAGE" .                              # from the repository root
docker push "$IMAGE"
GCP_PROJECT_ID=$PROJECT_ID GCP_REGION=$REGION GCP_SERVICE=$NAME GCP_MIGRATE_JOB=$NAME-migrate \
  GCP_WORKER_JOB=$NAME-worker GCP_CANDIDATE_TAG=candidate sh deploy/gcp/release.sh "$IMAGE"
```

(Run it only from a commit that has passed CI. `release.sh` exits 0 when done, 1 when a step failed, 2 for bad
settings and 143 or 130 when it was stopped with SIGTERM or Ctrl+C, which puts traffic back as a cancelled run does:
see section 2.)

## 3. Rolling back

If a release is live and wrong, move traffic back to a revision that was good. Traffic moves at once and Cloud Run
does not run its health checks again, so check the revision is one that really worked.

```sh
gcloud run revisions list --service "$NAME" --region "$REGION" --limit 10        # newest first
gcloud run services describe "$NAME" --region "$REGION" --format='yaml(status.traffic)'   # who serves now
gcloud run services update-traffic "$NAME" --to-revisions=REVISION_NAME=100 --region "$REGION" --project "$PROJECT_ID"
```

`release.sh` prints this exact command (with the previous revision filled in) when it rolls back by itself. To go
forward again, `gcloud run services update-traffic "$NAME" --to-latest ...` or simply deploy.

Four things to know:

- **The next push deploys forward again**, possibly the same broken code. Revert the commit on `main` (or fix it)
  before anything else is pushed, or the rollback lasts only until then.
- **The database does not roll back**, and need not: every migration is written to work under the release before
  it (add first, remove in a later release), so the previous code runs on the new schema. A migration that was not
  written that way is a bug, and the test `test_migration_safety.py` exists to stop it reaching `main`. If a
  release's data change is itself the problem, that is a restore (section 9), not a rollback.
- **The worker job still runs the new image.** If the problem is in the worker, or the new code must not run at
  all, point it back too: `gcloud run jobs update "$NAME-worker" --image OLD_IMAGE --region "$REGION"`. The image
  of any commit is `$REGION-docker.pkg.dev/$PROJECT_ID/$NAME/app:FULL_COMMIT_SHA`. Artifact Registry keeps the 20
  newest images whatever their age, and deletes untagged ones after 7 days and anything else after 90 days; a
  revision whose image has been cleaned away cannot start new instances, so roll back to a recent one.
- A rollback is not a setting change: Terraform will not undo it.

**Migrations and the previous revision.** The `migrate` job runs while the previous revision is still serving, and
a rollback puts old code on the newer schema, so every migration must work under the code that is live when it is
applied: add first, remove in a later release, and give a new `NOT NULL` column a `db_default` (the rule is in
`backend/AGENTS.md`, "Conventions to follow", and `backend/apps/core/tests/test_migration_safety.py` refuses the
ones that break it). Two early migrations predate the rule and are the exception: `audit` 0002 (the audit log's
`via` column) and `accounts` 0002 (a person's theme) added `NOT NULL` columns with no database default, so the code
that does not know them cannot write an audit entry (or a user) once they are applied, and every request that
changes something answers `500`. Nothing had been deployed when this was found, so it is history; but it means that
**rolling back across those two migrations by switching the revision alone does not work**: restore a database
backup taken before them (section 9) instead.

## 4. Looking at it

**Is it up?** `curl -s https://ADDRESS/api/health` answers `200` with a small JSON body when the application can
reach the database. (Use `/api/health`, not `/healthz`: Cloud Run reserves some paths that end in `z`.)
`/api/live` answers `200` without asking the database: it is what Cloud Run's liveness probe uses, so a database
outage shows as failing `/api/health` but never makes Cloud Run restart a healthy instance.

**Revisions and traffic**

```sh
gcloud run revisions list --service "$NAME" --region "$REGION" --limit 10
gcloud run services describe "$NAME" --region "$REGION"
```

**Logs.** The application writes to standard output and Cloud Run collects it (the gunicorn access log has the
method, path and status, and leaves the query string out; the worker logs one line per pass).

```sh
gcloud run services logs read "$NAME" --region "$REGION" --limit 100
gcloud run services logs read "$NAME" --region "$REGION" --freshness 1h --log-filter='severity>=ERROR'
gcloud run jobs logs read "$NAME-worker" --region "$REGION" --limit 50
gcloud run jobs logs read "$NAME-migrate" --region "$REGION" --limit 100 --order asc
```

or `gcloud logging read 'resource.type=cloud_run_revision AND resource.labels.service_name='"$NAME" --project
"$PROJECT_ID" --limit 50`; for a job, `resource.type=cloud_run_job` and `resource.labels.job_name`. Google documents
the label that names the execution as `labels.execution_name`. Logs are kept for Cloud Logging's retention period
(see the project's `_Default` log bucket), not for ever.

**Jobs**

```sh
gcloud run jobs executions list --job "$NAME-worker" --region "$REGION" --limit 10
gcloud run jobs executions describe EXECUTION_NAME --region "$REGION"
```

The worker should show a new execution every minute (or at the `worker_schedule` you chose; with `worker_on_demand` there is also one a few seconds after each email is queued, so a busy hour has many) and nearly all `succeeded`. A run of failures means it is
broken (section 12); a missing run means the Scheduler job is paused or disabled
(`gcloud scheduler jobs describe "$NAME-worker" --location "$REGION"`).

**Not set up by Terraform, and worth adding**: an uptime check on `/api/health`, an alert on failed worker
executions, and a billing budget with an alert. Nobody is told when the site is down unless you add these.

## 5. One-off commands

There is no shell on Cloud Run. A management command runs as a **Cloud Run job execution**: start one of the two
existing jobs with different arguments. The image's entry point is the application, so an execution is
`python manage.py <command>`; the container's command is part of the job, so only its **arguments** can be replaced
for one run (`--args`).

| Job | Its command | Use it for |
|---|---|---|
| `NAME-worker` | `python` | Any command: `--args=manage.py,COMMAND,...`. |
| `NAME-migrate` | `sh -c` | Re-running `migrate` and `seed_defaults` (the job's own arguments), or a command given as one string. |

```sh
# migrations and the seed step, as the pipeline runs them
gcloud run jobs execute "$NAME-migrate" --region "$REGION" --wait

# what the migration state is
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait --args=manage.py,showmigrations

# stray photo files that no row refers to: list first, and read the list before deleting anything
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait --args=manage.py,prune_item_images,--dry-run

# a Python statement: the statement has commas, so choose another separator for the list with ^#^
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
  '--args=^#^manage.py#shell#-c#from apps.accounts.models import User; print(User.objects.count())'
```

Read the output with the job's logs (section 4). A few rules:

- **`gcloud` has one way to put commas in a list value**: start the value with `^X^`, where `X` is a character that
  does not appear in your values, and separate the items with it (`^#^a#b,c` is two items, `a` and `b,c`). A
  Python statement with a comma, or an argument with a space, needs it, and the whole `--args=...` quoted. In
  PowerShell and `cmd.exe` the caret is itself an escape character and needs more of them (Google's `gcloud topic
  escaping` page); use Cloud Shell or Git Bash if that gets awkward.
- **`--update-env-vars KEY=VALUE`** sets variables for this execution only.
- An execution has the job's task timeout (300 seconds for the worker job, 900 for the migrate job); add
  `--task-timeout=900s` for a longer one. It is **not retried** (`max_retries` is 0), and it may run at the same
  time as a scheduled worker pass, which is safe: passes are written to overlap.
- Nothing you pass is secret. The arguments and variables are recorded with the execution, and Cloud Audit Logs may
  keep them, so never put a password or a key in them unless section 8 says so and you accept what it says.
- Whoever may do this may run **any** Django code against the production database. It is a production access
  right; give it as carefully as the database itself (section 11).

**Connecting to the database yourself** (to look, never as a habit): the Cloud SQL Auth Proxy, authorised by your
own Google account, which needs `roles/cloudsql.client` and `roles/secretmanager.secretAccessor` (Owner has both).
The database has a public address with no authorised networks, so nothing reaches it any other way.

```sh
cloud-sql-proxy --port 5432 "$PROJECT_ID:$REGION:$DB_INSTANCE"      # in one terminal; leave it running
PGPASSWORD=$(gcloud secrets versions access latest --secret "$NAME-database-password" --project "$PROJECT_ID") \
  psql "host=127.0.0.1 port=5432 dbname=logistics user=logistics_app sslmode=disable"    # in another
```

(`sslmode=disable` is about the short hop to the proxy on your own machine; the proxy encrypts the rest. The
names `logistics` and `logistics_app` are the module's `database_name` and `database_user` (locals in `settings.tf`). Do not use `gcloud sql
connect`: it is meant for authorised networks, which this instance deliberately has none of.)

## 6. Settings and secrets

Every setting the application reads on Cloud Run is an environment variable that Terraform sets, listed in
`terraform/cloud_run.tf` (`local.plain_env`) and described in `../../.env.example`. To change one, change the
Terraform input (or the fixed setting in `terraform/settings.tf`) and apply (section 2). The inputs that most often change:

| To do this | Set (in `terraform.tfvars`) |
|---|---|
| Fewer cold starts | `min_instances = 1` (costs one idle instance; section 10) |
| More capacity | `max_instances`, within the database tier's connection limit (the plan refuses a number the tier cannot carry) |
| More requests at once on the same small database | `gunicorn_threads` above the connections you can afford, with `database_pool_size` at those connections (section 7, "The connection pool") |
| A bigger database | `database_tier` (for example `db-custom-1-3840`); Cloud SQL restarts for a few minutes |
| Switch AI assistant access off | `mcp_enabled = false`, then apply and deploy |
| Switch the Telegram bot off (or on, with its other settings) | `telegram_enabled = false`, then apply and deploy (section 16) |
| Host the Telegram bot as a webhook straight to the site, not on Telegram Serverless (the web service then holds the bot token) | `telegram_webhook_enabled = true`, with `telegram_enabled = true`, then apply and deploy (section 17) |
| Sender mailbox (the display name is `email_from_name` in `settings.tf`) | `email_from_address` |
| The first administrator | `initial_admin_email` (only matters while no active administrator exists) |

**Rotating a secret** is in `terraform/README.md`, "Rotating a secret". The short version: the Microsoft client
secret is a new version added with `gcloud secrets versions add` (section 1.4); `SECRET_KEY` and the database password
are `terraform apply -replace=random_password.secret_key` / `random_password.database`; the six Telegram secrets
are added by hand like the SMTP password and rotated as section 16 says ("Rotating the secrets", and section 17,
"Rotating the webhook secret", for the webhook's). Secrets are read when an
instance starts (the `latest` version), so a new value reaches the service only when its instances are replaced (a
job execution starts a new container each time, so the worker job reads the newest value at its next run).

**Do not assume the Deploy workflow replaces them.** A rotation changes nothing in the service's definition (it
reads `latest`, whatever that is), and the workflow's image tag is the commit's SHA: run again on the commit that is
already live it uses the same tag, and `gcloud run services update` with an unchanged image and settings may create
no new revision, so no instance is replaced and the old secret stays in use. That has not been tried against a real
project (see "What has not been verified"), so check instead of trusting it. After every rotation:

1. Run the Deploy workflow (or push a commit).
2. Confirm a revision **newer than the rotation** exists and has the traffic:
   `gcloud run revisions list --service "$NAME" --region "$REGION" --limit 3` (the creation times) and
   `gcloud run services describe "$NAME" --region "$REGION" --format='yaml(status.traffic)'`.
3. If none appeared, push a commit that changes a file the workflow does not ignore, that is, anything but
   Markdown, `docs/`, the Dependabot file and `telegram-bot/`: its SHA is a new image tag, which changes the service's definition.
   (An empty commit changes no file at all, so whether the path filter lets it through is not certain; do not rely
   on it.) Then check again as in step 2.
4. Only then disable the old version of a secret you added by hand (the Microsoft sign-in certificate).

**The database password has a short burst of errors.** `terraform apply -replace=random_password.database` changes
the password on the database user at once, and the instances that are already running keep the old one, so every
*new* connection they open fails (an error page for the people who hit it) until the new revision takes traffic. Run the
apply and the deploy straight after one another, at a quiet hour, and expect a minute or two of it.

## 7. Sizing: connections and memory

Raising `max_instances`, `gunicorn_workers` or `gunicorn_threads` raises the number of database connections the
service may hold, and the plan refuses a combination the tier cannot carry:

    2 (revisions) x max_instances x workers x C + 2 (the jobs) + 10 (headroom)  must not exceed  max_connections

where `C`, the connections one worker holds, is `gunicorn_threads` (the default: a connection for every thread) or,
with the pool described below, `min(database_pool_size, gunicorn_threads)`.

**The "2 revisions" is the rollout.** Cloud Run's `max_instances` is a limit *per revision*, and every release runs
two revisions at once: the pipeline stages the new one beside the one that serves, moves traffic, and the old
revision's instances stay up, for many minutes, until Cloud Run retires them (a rollback does the same the other
way round). They keep the connections they opened: Django closes a connection only when a request starts or ends
on its thread, so an instance that no longer gets requests still holds everything it had. Under steady load both
revisions can therefore be full at the same moment, and counting one would let the new instances fail with `too
many connections` (a `500`) during the deploy window. The plan counts both.

The defaults (1 worker x 2 threads, at most 3 instances, no pool) are what the default `db-f1-micro`'s 25 connections
carry: 2 x 3 x 2 + 12 = 24. At 2 workers x 4 threads (the image's own default) that tier carries no instance at all,
`db-g1-small` carries 2 and a 3.75 GB tier 5; `terraform/README.md`, "Database connections", has the table. Three
instances of 2 concurrent requests each is enough for a handful of people using it together; raise the database tier
first if you need more, then `gunicorn_workers`, `gunicorn_threads` and `max_instances` with it. Memory is
the same kind of limit: each worker may decode one photo at a time, up to about 425 MB at the 40-megapixel limit,
so `memory` (default `2Gi`, at least `1Gi`) and `gunicorn_workers` move together and the plan checks that too. A big
upload on a small instance is the usual cause of a `503` from an instance that ran out of memory.

Decoding a photo takes memory in proportion to its *pixels*, not its file size, so the 10 MB upload limit does not
bound it; the bound is `MAX_PIXELS` (40 megapixels) in `backend/apps/inventory/images.py`. Measured on the API
image, on top of the roughly 75 MB each process already uses:

| Upload | Extra memory while it is processed |
|---|---|
| A typical 12 megapixel phone photo (JPEG or PNG) | about 80 MB |
| A 40 megapixel PNG without transparency | about 200 MB |
| A 40 megapixel PNG **with** transparency (the worst case) | about 350 MB (Pillow copies the picture to resize it) |

A process decodes one photo at a time, so the worst case is one such decode per gunicorn worker. To make it
smaller, lower `MAX_PIXELS` (memory scales with it: 20 megapixels roughly halves the figures; a larger photo is then
refused with a message asking the person to shrink it). Cloud SQL's
maintenance window (Sundays 19:00 UTC by default) restarts the database for about a minute; requests during it
fail and then recover.

### The connection pool (optional)

On the smallest tier the connections, not the CPU, are what limit the service, and most of what a thread does
needs none: the single-page app's files, the probes and (after its first lookup) a photo stream are served by
Django too, and without a pool each thread still keeps a connection of its own. **`database_pool_size`** (default `0`,
no pool) gives each gunicorn worker one pool, shared by its threads: a request borrows a connection when its view
first needs one and gives it back when the request ends, so a worker can run more threads than it has connections.
Nothing else changes: Cloud Run is still told to send an instance one request for each thread, the migrate and worker
jobs are untouched, and with the setting at `0` the environment is exactly what it was.

How to choose, on the smallest tier (`db-f1-micro`, 25 connections), worked through once:

1. The budget is the same 24 of 25 as before: `2 revisions x max_instances 3 x 1 worker x C + 2 + 10`, so `C` can be
   at most 2 (2 x 3 x 2 + 12 = 24; `C` = 3 would be 30).
2. Without a pool `C` is the number of threads, so 2 threads: 2 requests at once in an instance, 6 across three.
3. With `gunicorn_threads = 8` and `database_pool_size = 2`, `C = min(2, 8) = 2`: the same 24 connections, the same
   3 instances, and 8 requests at once in an instance (24 across three). (Without the pool 8 threads would need
   2 x 3 x 8 + 12 = 60, and the plan refuses it.)
4. What the 8 threads can do with 2 connections depends on the requests. A request that uses the database holds a
   connection for all of it (every request is one transaction), so no more than 2 requests *that query* can run at the
   same moment in an instance; the other threads serve what needs none, or wait. A request that finds both busy waits
   up to **10 seconds** and is then answered `503` (`{"detail", "code": "service_busy"}`, `Retry-After: 5`; the
   assistant endpoint answers the same in JSON-RPC's shape, the health probe says `unavailable`). A photo upload
   decodes and stores the picture inside the request's transaction, so it holds its connection for as long as that
   takes, and on a pool of 2 two people uploading at once make a third person's page wait.
5. So size the pool for the requests that query at once, not for the threads, and use the threads for the rest. A
   pool equal to `gunicorn_threads` is the cautious first step: no connection count changes and no thread can wait for one.

The pool's size counts in full: the plan uses `min(database_pool_size, gunicorn_threads)` per worker, never an average.
The pool opens a connection when it is first asked for one and keeps none in reserve, but it can only be relied on to
*grow*: closing an unused connection is a background task, and Cloud Run gives an instance CPU only while it serves a
request (`cpu_always_allocated` is false), so an idle instance may keep every connection it opened, which is why an old
revision still counts in full. What it does not wait for is a dead connection: each connection is tested when it is
borrowed, so a connection the database or the connector closed while the instance slept is replaced, in the same
request, without an error (measured with `pg_terminate_backend` against PostgreSQL; the Cloud SQL connector was not
available, section "What has not been verified"). What to look at: `service_busy` and `503`s in the service's log
mean the pool is too small for what runs at once (raise `database_pool_size`, and the tier if the budget does not
allow it); `psycopg.pool` warnings (`discarding broken connection`, `error connecting`) mean the database was
closing connections or not answering.

## 8. If nobody can sign in

People have no passwords. A broken Microsoft setup locks everyone out, administrators included. In rising order of
force; stop at the first that fits.

**The Microsoft sign-in certificate is wrong, was lost, or must be replaced.** Make a new one, add it as a new
version and upload its certificate to the app registration (section 1.4, steps 4 and 5); remove the old certificate
from the registration once the new one works. The service reads `latest` when an instance starts, so it reaches users once
instances are replaced. A new secret version does not make a new revision by itself, and running the Deploy workflow
again on the commit that is already live may not make one either (section 6, "Rotating a secret", explains why and
has the steps): after the workflow, check that a revision newer than the new secret exists and has the traffic, and
if none does, push a commit that changes a file other than Markdown (or deploy by hand, section 2, if GitHub is
unavailable). Then disable the old version: `gcloud secrets versions disable VERSION --secret
"$NAME-microsoft-client-certificate"`.

**No administrator can sign in, or there is none.** The migrate job creates the first administrator from
`initial_admin_email`, but only while no **active** administrator exists, and it does so only for an email that is
new or has a role that is not Admin. Two jobs fix every other case, with no password and nothing opened to the
internet (run them as in section 5):

```sh
# See who exists
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
  '--args=^#^manage.py#shell#-c#from apps.accounts.models import User; print(list(User.objects.values_list("email", "is_active", "role__name", "microsoft_oid")))'

# Reactivate a person and let them bind to a Microsoft account again (a recreated Microsoft account has a new id)
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
  '--args=^#^manage.py#shell#-c#from apps.accounts.models import User; print(User.objects.filter(email__iexact="person@your-domain").update(is_active=True, microsoft_oid=None))'
```

(`microsoft_oid=None` is "invitation pending": the next successful sign-in with that email binds it afresh.)
To make a **new** person the administrator, set `initial_admin_email` to them, `terraform apply`, and run the
migrate job (`gcloud run jobs execute "$NAME-migrate" --region "$REGION" --wait`); this works only while the
previous administrators are all inactive. Note that it does **not** reactivate a person who is already an
Administrator but switched off: the output still says "Initial administrator: ..." and nothing changes; use the
second command for that.

**Last resort: the Django admin and a password.** This is the one route that gives a person a password, and it
exposes a login page to the internet while it is on. Use it only when Microsoft itself cannot be fixed quickly and
people must keep working. A session from it also works in the application itself.

1. In `terraform.tfvars` set `enable_django_admin = true`, `terraform apply`, and run the Deploy workflow, so a
   revision with `ENABLE_ADMIN=true` takes traffic. The admin is then at `https://ADDRESS/django-admin/`.
2. Create a temporary administrator with a long one-time password (it is recorded with the execution, see
   section 5, so it must be disposable and never one you use anywhere else):

   ```sh
   PASSWORD=$(openssl rand -hex 24); echo "$PASSWORD"          # copy it now
   gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
     --update-env-vars "DJANGO_SUPERUSER_PASSWORD=$PASSWORD" \
     --args=manage.py,createsuperuser,--noinput,--email,you@your-domain,--display_name,Break-glass
   ```

3. Sign in at `/django-admin/` with that email and password, and do what must be done (invite people, edit a user).
4. **Afterwards**, switch the account off (`update(is_active=False)` as above), set `enable_django_admin = false`,
   apply, and deploy. Delete the execution if you like (`gcloud run jobs executions delete EXECUTION_NAME --region
   "$REGION"`); it is not a guarantee that the password is gone from Google's audit logs, which is why it must be
   one-time.

**A leaked AI assistant access key or connection.** The owner revokes the key, or disconnects the assistant, on
their Profile page. If they cannot, an operator revokes every active key of a person with a job, and ends their
connections with a second one (an assistant that signed in holds a refresh token, so revoking only its access
token would let it renew):

```sh
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
  '--args=^#^manage.py#shell#-c#from apps.accounts import services; from apps.accounts.models import AccessToken; print([services.revoke_token(t, t.user) for t in AccessToken.objects.filter(user__email__iexact="person@your-domain", revoked_at__isnull=True, connection__isnull=True)])'
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
  '--args=^#^manage.py#shell#-c#from apps.accounts import oauth; from apps.accounts.models import OAuthConnection; print([oauth.disconnect(c, c.user).pk for c in OAuthConnection.objects.filter(user__email__iexact="person@your-domain", revoked_at__isnull=True)])'
```

Deactivating the person cuts their keys and connections off too, but reactivating them revives every one that has
not expired or been revoked. To switch the whole endpoint, sign-in included, off, `mcp_enabled = false`, apply,
deploy. Section 15 has the rest of the guidance (the settings, what a stolen key can do, finding a key from its
string).

## 9. Backups and restores

**What is backed up, and where.**

| What | Protected by | Kept for |
|---|---|---|
| The database | Cloud SQL automated backups, daily in a window that opens at 18:00 UTC (`database_backup_start_time` in `settings.tf`; 02:00 in Singapore), and point-in-time recovery from the write-ahead log. | 14 backups (`database_retained_backups`, `settings.tf`); 7 days of log (`database_pitr_retention_days`). When the instance is deleted, a final backup is kept 30 days and the existing automated ones are kept too. |
| Equipment photos | Object versioning on the photo bucket: a deleted or overwritten photo is kept as a noncurrent version. Cloud Storage's own soft delete (7 days by default) is on top. | Noncurrent versions for 30 days (`photo_noncurrent_retention_days`, `settings.tf`). |
| Terraform's state | The state bucket's versioning. | Until you delete it. |
| The generated secrets | They are in Terraform's state, and Secret Manager keeps versions. | |

There are no backup scripts in the repository: the commands below are Google's own.

**What these do not protect against.** Versioning does not survive someone deleting the bucket or the project, or
disabling versioning (an account with `roles/storage.admin` can), and the Cloud SQL backups belong to the same
project as the instance. There is no copy in another project or region. If the photos or the database matter that
much, add a scheduled copy to a second project; Terraform does not build one. A database restore is also not
selective: it returns **all** of the database to the chosen moment.

**Before a risky release** (a large migration, say), take a backup you can name:

```sh
gcloud sql backups create --instance "$DB_INSTANCE" --description "before RELEASE-NAME" --project "$PROJECT_ID"
gcloud sql backups list --instance "$DB_INSTANCE" --project "$PROJECT_ID"
```

**Restoring the database to a backup.** This **overwrites all the data** on the instance with the backup's, and
the instance is unavailable while it runs (some minutes). The site is down for that time, so tell people.

```sh
# 1. Keep today's state too, in case the restore turns out to be the wrong move
gcloud sql backups create --instance "$DB_INSTANCE" --description "before restoring BACKUP_ID" --project "$PROJECT_ID"
# 2. Stop the worker from mailing people from a database that is about to change
gcloud scheduler jobs pause "$NAME-worker" --location "$REGION" --project "$PROJECT_ID"
# 3. Restore (asks to confirm)
gcloud sql backups restore BACKUP_ID --restore-instance "$DB_INSTANCE" --project "$PROJECT_ID"
# 4. The restored schema may be older than the code: apply any missing migrations
gcloud run jobs execute "$NAME-migrate" --region "$REGION" --wait
# 5. Put the Scheduler job and the backup settings back as Terraform has them
terraform -chdir=deploy/gcp/terraform apply        # from the repository root
```

Why step 5: Google documents that restoring resets the instance's backup configuration to the defaults, and
Terraform re-applies its own; the same apply sets the Scheduler job back to running. If the application cannot
reach the database after a restore, the database user's password may have gone back to the one in the backup;
`terraform apply -replace=google_sql_user.app` sets it to the current secret (not tried). A backup of an **older
release's** schema restores an older schema, and step 4 brings it forward.

**Restoring to a moment in time** (point-in-time recovery, for example "just before the bad import at 10:42"). It
always makes a **new** instance; it never rewinds the live one:

```sh
gcloud sql instances clone "$DB_INSTANCE" "$DB_INSTANCE-recovered" --point-in-time '2026-12-12T02:41:00.000Z' --project "$PROJECT_ID"
```

The time is UTC, in RFC 3339, and must be inside the retention window. Connect to the clone with the Auth Proxy
(section 5, using its own connection name) and look. To bring the whole database to that moment, back the clone up
and restore that backup onto the live instance, which is the procedure above with `--backup-instance`:

```sh
gcloud sql backups create --instance "$DB_INSTANCE-recovered" --project "$PROJECT_ID"
gcloud sql backups list --instance "$DB_INSTANCE-recovered" --project "$PROJECT_ID"
gcloud sql backups restore BACKUP_ID --restore-instance "$DB_INSTANCE" --backup-instance "$DB_INSTANCE-recovered" --project "$PROJECT_ID"
```

To bring back only some rows, copy them out of the clone with `pg_dump` and `psql` instead. Delete the clone when
you finish (`gcloud sql instances delete "$DB_INSTANCE-recovered"`; if it refuses because deletion protection came
with the copy, `gcloud sql instances patch "$DB_INSTANCE-recovered" --no-deletion-protection` first). It costs
money until you do. Google limits how many restores an instance may take in a short period (three in 30
minutes, at the time of writing), so do not try them in a hurry.

**Restoring photos.** A photo the application deleted is kept as a noncurrent version for 30 days:

```sh
gcloud storage ls --all-versions "gs://$PROJECT_ID-$NAME-photos/items/ITEM_ID/"      # default bucket name; see terraform output photo_bucket
gcloud storage cp "gs://BUCKET/items/ITEM_ID/FILE#GENERATION" "gs://BUCKET/items/ITEM_ID/FILE"
```

A deleted photo's database row is gone too, so the restored file reaches the application only if the row is
restored from a database backup. On its own it is an orphan that `prune_item_images` would delete.

**Keeping the database and the photos in step.** They are separate, and a restore of one does not touch the other.
After restoring the database to an earlier time, a photo uploaded since then is a file with no row (an orphan,
harmless; `prune_item_images --dry-run` lists it), and a photo deleted since then is a row whose file may be
missing (it is listed and will not load; delete it in the application and upload it again, or restore the file
from its noncurrent version).

## 10. Cold starts and cost

**Cold starts.** At `min_instances = 0` (the default) nothing runs when nobody is using the site, and the first
request after a quiet spell waits while Cloud Run starts an instance, Django starts, and the database connection is
made: several seconds, with extra start-up CPU on (`startup_cpu_boost`). The start-up probe allows two minutes.
`min_instances = 1` removes the wait for the price of one instance's idle time. For a site used a few times an
hour by a committee, the default is the right one; consider `1` if people complain, or while an event makes the
site busy. The worker is a job, not an instance, so it is not affected by this.

**What costs money while nobody is using it** (the figures change; use Google's pricing calculator for the
current ones, none is written here):

- **The Cloud SQL instance** runs all the time and is nearly all of the bill. It is the cheapest tier by default:
  `db-f1-micro`, shared-core, 25 connections, no service level agreement, enough for a handful of people at once. For a site people depend on, use
  `db-custom-1-3840` or larger (`database_tier`), and think about `database_availability_type = "REGIONAL"` (a local in `settings.tf`, `ZONAL` as shipped)
  (a standby in another zone, about twice the price). Its disk, its backups and its point-in-time logs are charged too.
- **Cloud Run instances kept warm** (`min_instances` above 0), and CPU or memory used while requests are served.
- **The photo bucket's storage**, including the noncurrent versions it keeps for 30 days.
- **Secret Manager** (eight secrets) and **Artifact Registry** storage (the cleanup policies keep it small).
- **Cloud Scheduler**'s one job, normally inside its free allowance, and **network traffic out** of Google Cloud.

Set a billing budget with an alert on the project; Terraform does not create one.

## 11. Security notes

- **The service is public.** `allUsers` has `roles/run.invoker`, because the application signs people in itself
  (Microsoft, invite-only) and refuses every API call without a session. Apart from the sign-in endpoints, the web
  app's own files and `/api/health`, the only endpoint that answers without a session is the AI assistant endpoint
  `/api/mcp`, and that answers only to a personal access key or an OAuth access token (plus the sign-in
protocol's own endpoints under `/api/oauth/` and the two discovery documents, which have to be public: an
assistant calls them before it has anything), and the Telegram bot's gateway `/api/telegram/gateway`, which
answers only to the gateway secret (and with `telegram_enabled` false, not at all), and with option B (section 17)
its webhook `/api/telegram/webhook`, which answers only to Telegram's secret token. To close
  the service to the internet, set `allow_public_access = false` and give the people who need it `roles/run.invoker`.
  **The Deploy workflow as shipped does not support that, and a plan says so** (a warning, not a refusal): its
  smoke tests call the candidate and live addresses without credentials, so Cloud Run answers `403`, the candidate
  fails its smoke test and nothing is ever released (traffic does not move, so nothing is broken either).
  Supporting a private service means giving each smoke test a Google identity token for the service's address, made
  for an account that holds `roles/run.invoker` on it (`smoke.sh` takes one extra header in `SMOKE_HEADER`;
  Cloud Run reads `X-Serverless-Authorization: Bearer TOKEN` and leaves `Authorization` to the application). Cloud
  Run's documentation says the token's audience stays the service's URL even for a tagged address. What has not
  been built, or tried, is making the tokens: `google-github-actions/auth` documents its ID tokens as lasting at
  most ten minutes, shorter than a release can take, so `release.sh` would have to make one when each smoke test
  runs, and the deploy account would need to be allowed to make tokens for itself. Nobody can reach a private
  service without a Google identity either, so people would need something in front of it, such as
  Identity-Aware Proxy or a load balancer, which this module does not build. An organisation policy that limits
  sharing to your own domain refuses the `allUsers` grant, and the plan then fails with that policy's message;
  `allow_public_access = false` gets past it, and then the pipeline needs the change above.
- **No keys anywhere.** GitHub reaches Google through Workload Identity Federation: a short-lived token, accepted
  only for this repository, the `main` branch and the `production` environment (`terraform output
  workload_identity_attribute_condition` prints the exact condition). No service account key exists, and the
  pipeline has no secrets, only variables. The photo bucket and the database take the service accounts' identity
  (Application Default Credentials and the Cloud SQL connector), not keys.
- **Two service accounts, each with only its own secrets.** The web service runs as `NAME-run` and the `migrate`
  and `worker` jobs (and so every one-off command, which is an execution of the worker job) as `NAME-jobs`. The
  web service is the one workload reachable from the internet, so it can read `SECRET_KEY`, the database password,
  the Microsoft sign-in certificate and the Telegram gateway, previous gateway and login secrets, **not the SMTP
  password or the Telegram bot token**: it only queues mail and Telegram messages, the worker sends them. **The one
  exception is option B** (`telegram_webhook_enabled`, section 17): the site then answers Telegram itself, so the web
  service also reads the webhook secret, its previous value and the bot token (nine secrets, not six). That is the
  price of that option, a token that can send messages as the bot in the one workload the internet reaches, and the
  reason it is off by default. The jobs
  can read `SECRET_KEY`, the database password, the SMTP password and the Telegram bot token, **not the Microsoft
  sign-in certificate or the gateway, webhook and login secrets** (in either option): nothing they do signs anyone in or answers the bot. Each
  workload is given as environment variables only the secrets it uses (the `migrate`
  job two: it neither signs anyone in, nor sends, nor answers the bot), but the limit that matters is what the account may read through
  the Secret Manager API, and the table in `terraform/README.md`, "Who may do what", lists it. Both accounts reach
  Cloud SQL and the photo bucket (the jobs need the bucket for `prune_item_images`).
- **Whoever can deploy can run code as the application.** A push to `main` that passes CI becomes the running
  application, which can read the database password, `SECRET_KEY`, the Microsoft secret and every photo. So the
  real gate on production is **who may merge to `main`** (use branch protection with required reviews and CI),
  and, if you want a second person, required reviewers on the `production` environment. The deploy account itself
  is narrow: it cannot read a secret, cannot change who may call the service, and may act only as the web
  service's and the jobs' accounts. The same goes for anyone who may run a job with other arguments (section 5): treat that as database access.
- **The worker's trigger is narrower still.** The Scheduler account holds `roles/run.invoker` on the worker job,
  which allows starting it but not overriding its arguments, so it cannot be made to run anything else. With
  `worker_on_demand` the web service's account (`NAME-run`) holds the same role on the same job, so a compromised web service can
  start the worker (which only does what the worker always does) and nothing more.
- **The database has a public address but no authorised networks**, so no connection from the internet is
  possible; it takes TLS only (`ENCRYPTED_ONLY`) and is reached through a connector that checks IAM. Deletion
  protection is on, in Terraform and in Cloud SQL itself.
- **Photos are private** in every way Cloud Storage can say so (uniform access, public access prevention enforced,
  no CORS), and only the web and jobs accounts can read them. Browsers never see the bucket; the application serves each
  photo after checking the person's permission.
- **The state bucket holds secrets** (section 1.1). Restrict it to the people who run Terraform.
- **Cookies and headers.** Production runs with `DEBUG=false`, HTTPS-only cookies and the security headers that
  Django's SPA middleware adds (`backend/apps/core/AGENTS.md`). The Django admin is off unless `enable_django_admin` is set.
- **AI assistant keys.** Section 15 and `../../docs/mcp.md` cover what a key can do.
  The per-person rate limit (`MCP_RATE_LIMIT_PER_MINUTE`, 120 by default, shared by all of a person's keys) is
  counted in the database (the `mcp_ratecounter` table, one short write per call), so it is shared by every
  instance and survives scaling to zero. It is still a brake, not a quota: a fixed one-minute window allows a
  burst of up to twice the figure across a boundary.
- **The Telegram bot's gateway secret is a bearer secret.** `POST /api/telegram/gateway` is public like the rest
  of the service (the bot on Telegram Serverless has no Google identity), and what protects it is the gateway
  secret in `Authorization: Bearer`, compared in constant time (a missing or wrong one is one identical `401`; none
  configured is a `503`, never "open"). Whoever holds that secret can act as any linked Telegram account at that
  person's chosen access, so it is held by the web service alone and by the bot's own storage. Section 16 says what a
  leaked one allows and how to rotate it.
- **The webhook secret (option B) is a bearer secret too.** `POST /api/telegram/webhook` is public like the rest of
  the service, and what protects it is the secret token Telegram sends in `X-Telegram-Bot-Api-Secret-Token` (the
  value `telegram_webhook set` gave Telegram), compared in constant time (a missing or wrong one is one identical
  `401`; none configured, or no bot token, is a `503`, never "open"). Whoever holds it can post an update as any
  linked Telegram account at that person's chosen access, exactly as with the gateway secret, so it is held by the web
  service and by nothing else: no job holds it, and `telegram_webhook set` is not a job for that reason. The bot token
  in the same workload can send as the bot and re-point the webhook. Section 17 says what each allows and how to
  rotate them.

All of these are what the code and Google's documentation predict; none was observed on a real project.

| Symptom | Likely cause | What to do |
|---|---|---|
| The Deploy run says "Deployment is not set up". | `GCP_PROJECT_ID` is not a repository variable. | Section 1.3. |
| "These repository variables are not set: ..." | One of the eight required ones is missing (`GCP_CANDIDATE_TAG` is optional). | `terraform output -raw github_repository_variables`. |
| The *Authenticate to Google Cloud* step is refused. | The token does not meet the provider's attribute condition: another repository, a branch other than `main`, or a job without `environment: production`. | `terraform output workload_identity_attribute_condition`; check `github_repository`, `github_environment` (the branch is fixed at `main` in `settings.tf`). |
| The release stops at the migrate job. | A migration failed. | Read `gcloud run jobs logs read "$NAME-migrate" --region "$REGION"`. The previous revision still serves. Fix forward, push again. |
| The candidate's smoke test fails with `400`. | The candidate's host name is not in `ALLOWED_HOSTS`: `GCP_CANDIDATE_TAG` differs from Terraform's `candidate_tag` (`settings.tf`), the service `name` is too long for the address, or `gcloud` reports a different form of the tag address. | Compare `terraform output allowed_hosts` with the address in the log. |
| The release stops at the migrate job with `permission denied for schema public`. | PostgreSQL 15 and later let only the database's owner create tables in the `public` schema. Cloud SQL makes every built-in user a member of `cloudsqlsuperuser`, which should cover the application's user; that has not been seen on a real instance. | Google's documented fix is `GRANT ALL ON SCHEMA public TO cloudsqlsuperuser;`. Run it as the `postgres` user: give that user a password (`gcloud sql users set-password postgres --instance "$DB_INSTANCE" --prompt-for-password`), connect as in section 5 with `user=postgres`, and then run the Deploy workflow again. |
| The candidate's smoke test fails with `503`, `504` or times out. | The new revision cannot start: it cannot reach the database, `DB_PASSWORD` does not match, or a secret has no usable version or the account the workload runs as cannot read it (`NAME-run` for the service, `NAME-jobs` for the jobs). | `gcloud run services logs read "$NAME" --region "$REGION" --limit 100`; section 6 on secrets. |
| The service shows Google's "hello" page. | No real deploy has finished yet. | Run the Deploy workflow. |
| Every worker execution fails. | Before the first deploy, expected. After it, the job failed: read its log. | `gcloud run jobs executions list --job "$NAME-worker" --region "$REGION"`, then the logs. |
| Microsoft says the redirect URI does not match (AADSTS50011). | The Entra app registration lacks the exact address, or the site is reached at a different address. | Register `terraform output -raw microsoft_redirect_uri`; set `custom_domain` if you use another domain. |
| The sign-in page offers no Microsoft button, or sign-in says it is not set up. | The tenant ID, the client ID or a usable certificate is missing: the secret still holds the placeholder, or its key and certificate do not belong together (the log says "MS_CLIENT_CERTIFICATE is set but unusable"). | Section 1.4, step 4. |
| Microsoft refuses the application's credential (AADSTS700027, or a key that was not found). | The certificate in the secret is not the one uploaded to the app registration, or it was removed there. | Upload the certificate from the secret, or section 8, first case. |
| Sign-in succeeds at Microsoft and the application says you are not invited. | The email is not in *Users*. | Invite it (as an administrator), or section 8. |
| Sign-in looks fine and drops you back at the sign-in page, or a form fails with `403`. | The address in the browser is not `PUBLIC_BASE_URL` (a custom domain without `custom_domain` set). | Set `custom_domain` (or `public_base_url`), apply and deploy. |
| No email arrives. | The worker is failing or paused, or the SMTP settings are wrong (`smtp_host`, `smtp_username`, the password in the `NAME-smtp-password` secret, an `email_from_address` the SMTP service will not send as). | *Email outbox* in the application shows each message's last error; check the worker's executions. |
| A photo upload fails with `403` or `Permission denied`. | The web service's account (`NAME-run`) cannot reach the bucket, or `MEDIA_BACKEND` is not `gcs`. | Terraform sets both; look for drift, `terraform plan`. |
| Big uploads get a `503`. | The instance ran out of memory. | Raise `memory` (section 7), apply, deploy. |
| `FATAL: remaining connection slots are reserved ...` in the logs. | More connections than the database tier allows. | Lower `max_instances` or raise `database_tier`; the plan normally refuses this. |
| `503` with `"code": "service_busy"` (and `Retry-After`), or `psycopg.pool` warnings in the logs. | `database_pool_size` is on and every connection was busy for 10 seconds, or the database did not answer. | Section 7, "The connection pool": raise `database_pool_size` (and the tier if the budget does not allow it), or find what holds connections for long. |
| An assistant gets `401` from `/api/mcp`. | The key is missing, mistyped, revoked, expired, or its owner is deactivated; the application deliberately does not say which. | The person checks **My profile**, or makes a new key. |
| An assistant gets `404` from `/api/mcp`. | The address is wrong (it must end `/api/mcp`), or `mcp_enabled` is `false`. | Section 15. |
| An assistant gets `403` from `/api/mcp`. | The request carried an `Origin` that is neither `PUBLIC_BASE_URL` nor in `CSRF_TRUSTED_ORIGINS`. Desktop assistants send none; a browser-based one on another site is refused on purpose. | Use a desktop or server-side client. |
| An assistant gets `429` from `/api/mcp`. | Its owner went over `mcp_rate_limit_per_minute` (all of a person's keys share the one allowance). | It should wait for `Retry-After`; if it is looping, stop it. |
| `/api/telegram/gateway` answers `404`. | `telegram_enabled` is `false` (or the deployed revision predates it), or the address is wrong. | Section 16. |
| `/api/telegram/gateway` answers `503`, with "The Telegram gateway has no secret configured" in the service's log. | Neither `NAME-telegram-gateway-secret` nor its previous value holds a real value: the placeholder reads as not set, or the revision predates the value. | Add the value and deploy a new revision (section 16, step 5 and the check after it). |
| The bot says nothing to anyone, and Cloud Run's request log shows `401` for `POST /api/telegram/gateway`. | The secret the bot holds is not the one in `NAME-telegram-gateway-secret` (or `...-previous`). The bot is silent in the chat on a `401`, on purpose: only an operator can fix it. | Give the bot the value again (`telegram-bot/README.md`, step 3), or rotate (section 16). |
| People get no Telegram notifications, and the Profile page says the bot cannot message them. | They never opened the bot or blocked it, or `NAME-telegram-bot-token` still holds the placeholder, or the bot is switched off. | `gcloud run jobs executions list --job "$NAME-worker"`; the worker's log names the refusal (`Telegram message N failed`); section 16. |
| "Log in with Telegram" fails, or is not offered. | `telegram_oidc_client_id` is blank, the client secret is still the placeholder, or the Allowed URL in @BotFather is not `terraform output -raw telegram_login_redirect_uri`. | Section 16, step 3. The code ways of linking still work. |
| `/api/telegram/webhook` answers `503`, with "The Telegram webhook has no secret configured" or "has no bot token to answer with" in the service's log. | Option B: `telegram_webhook_enabled` is `false` (the web service is then given neither the webhook secret nor the bot token), or the secret or the token still holds the placeholder, or the revision predates the value. | Section 17, steps 3 and 4; add the value and deploy a new revision. |
| The bot says nothing, and `python manage.py telegram_webhook info` shows a last error such as `401` or `503`, or "No webhook is set" / a webhook somewhere else. | Option B: Telegram holds a different secret token from the site's, the site cannot answer yet, or the bot's webhook was replaced (`npx tgcloud webhook sync` puts it back on Serverless; a bot has one webhook). | Section 17, step 6; `telegram_webhook set` again. |
| A change to a setting did nothing. | The new revision takes no traffic until a deploy. | Run the Deploy workflow (section 2). |

## 13. Custom domain

Set `custom_domain` to make the application treat a domain as its own address: it becomes `PUBLIC_BASE_URL`, joins
`ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`, and the run.app address keeps working. That alone creates nothing, which
is right when something else answers for the domain. To have Cloud Run answer for it, also set
`create_domain_mapping = true`, after verifying the domain for the account that runs Terraform, create the DNS
records in `terraform output dns_records`, and wait for the certificate (up to an hour).

Cloud Run documents domain mapping as a **preview** feature, available in some regions only, with extra latency and
none of the load balancer's features. For a production site a global external Application Load Balancer with a
serverless network endpoint group in front of the service is the supported route; the module does not build it.
If you do, set `public_base_url` to its address. Either way the Microsoft redirect URI changes: register the new one
(`terraform output -raw microsoft_redirect_uri`) **before** people use the new address, and renew the old
registration only when you retire it.

## 14. Teardown

Deletion protection stops a careless `terraform destroy`, and the photo bucket cannot be destroyed while it holds
objects. To remove everything, deliberately:

1. `deletion_protection = false` in `terraform.tfvars`, then `terraform apply` (it unlocks the Cloud SQL instance, the
   service and the jobs).
2. If you mean to lose the photos, empty the bucket, including its old versions:
   `gcloud storage rm --recursive --all-versions "gs://BUCKET/**"`.
3. `terraform destroy`.

Cloud SQL keeps a final backup for 30 days and the automated backups that existed, so a deleted database can still
be restored into a new instance in that time. The enabled APIs stay on. The state bucket is not part of the
module: delete it by hand if the project goes too. Names are not free again at once: a Cloud SQL instance name
cannot be reused for about a week, and a Workload Identity pool or provider ID not for 30 days. Remove the GitHub
repository variables and the Entra redirect URI as well. The Telegram bot is not part of this: its code runs on
Telegram's infrastructure and Terraform never touched it, so switch it off first (`telegram_enabled = false`, apply,
deploy) and, if the bot is going too, revoke its API token and its CLI access token in @BotFather and remove the
`telegram-bot` GitHub environment.

## 15. AI assistant access (MCP)

People can let an AI assistant (Claude Code, an editor such as VS Code or Cursor, or any program that speaks the
Model Context Protocol) look things up and carry out the loan and storage steps **as themselves**. Each person
either signs a Claude connector in (they paste `PUBLIC_BASE_URL` plus `/api/mcp` into Claude, sign in on the
tracker's consent screen and choose *Read only* or *Read and act*) or makes an *access key* on their own **My
profile** page and gives it to the assistant, which sends it in an `Authorization: Bearer` header to the same
address. The user guide is [`../../docs/mcp.md`](../../docs/mcp.md); the design is in `backend/apps/mcp/AGENTS.md`.

**There is nothing to install or register.** It is part of the service: no extra container and no Entra app
registration. The Django application serves `/api/mcp` (with and without the trailing slash: a redirect would turn
the POST into a GET and drop the key) and passes the `Authorization` header through.

- **Sign-in (OAuth) needs `PUBLIC_BASE_URL` to be right.** Every address in the discovery documents
  (`/.well-known/oauth-authorization-server` and `/.well-known/oauth-protected-resource`) is built from it, never
  from the request, so a wrong value, or `http` where people use `https`, makes every connector fail with an error
  that looks like an address mismatch. The consent screen is the application's own page (`/oauth/authorize`); the
  protocol endpoints are under `/api/oauth/`. After a `401`, an OAuth client may also probe `/authorize`, `/token`,
  `/register` (and any path beneath those, such as `/token/x`) and other `/.well-known/oauth-*` paths; the
  application answers those with a plain `404` instead of the web app's `index.html`
  (`backend/apps/core/AGENTS.md`). Registration is open by design (that is how a connector sets itself up) and is
  bounded: 60 a minute for the whole site, 5000 clients, unused ones removed after 30 days.
- The key is checked by the application. Only a hash of it is stored, so a database backup holds no usable key.

### Settings

Terraform's `mcp_enabled` (default `true`) and `mcp_rate_limit_per_minute` (default `120`) reach the service as
`MCP_ENABLED` and `MCP_RATE_LIMIT_PER_MINUTE`, and take effect with the next deploy (section 6).

- `mcp_enabled = false` makes `/api/mcp` **and the OAuth endpoints** answer `404` to everyone, as if they were not
  there. Keys and connections stay valid and work again when it is switched back. The web app and the Profile page
  are unaffected, so a person can still disconnect.
- `mcp_rate_limit_per_minute` is the number of requests each **person** may make a minute, all of their keys
  together (a batch counts one per message), so giving someone more keys does not give them more speed. Past it the
  application answers `429` with `Retry-After`. `0` turns the limit off.

**The rate limit is a backstop, not a quota.** It is counted in the database (one row per person in the
`mcp_ratecounter` table, one short write per call), so a person gets the limit in total, however many workers or
instances there are, and the count survives a restart and scaling to zero. It is a fixed one-minute window, so a
burst of up to twice the limit is possible across a boundary. That is enough to stop an assistant that is stuck
in a loop. The table is created by the ordinary `migrate` job and tidied daily by the worker (rows untouched for
a day are deleted); there is nothing to set up. If the count cannot be made (the database is unreachable) the
limit **fails open**: requests are served uncounted and the log shows `MCP rate limit not applied, the count
could not be made` (with the kind of error). Look for that line if a limit seems not to work.

### Cutting off a key

| Situation | What to do | Effect |
|---|---|---|
| The person still has the key, or can reach the app | They open **My profile** and choose **Revoke** (a key) or **Disconnect** (an assistant that signed in) | Immediate; that one key or connection only. |
| The person is not around, or you want every key and connection of theirs gone | The two jobs in section 8 ("A leaked AI assistant access key or connection") | Immediate; every working key and connection of that person. |
| Someone should lose all access for now | **Users**, edit the person, untick **Can sign in** | Immediate; all their keys and connections stop working and they cannot sign in. **Reversible**: ticking it again brings back every one that has not expired or been revoked. |
| Everything must stop | `mcp_enabled = false`, `terraform apply`, then the Deploy workflow | `/api/mcp` **and the OAuth endpoints** answer `404` to everyone. Keys and connections stay valid and work again when you set it back. |

An administrator cannot revoke another person's key from the application: revoking is the owner's act, and
deactivating the person is the administrator's tool. For a key that has leaked, **revoke first** (section 8), because
a deactivated person's keys work again when they are reactivated.

**A key has leaked and you have only the key** (a secret scanner flagged an `lt_pat_...` string in a repository or
a chat, say). Only the key's SHA-256 hash is stored, so look the row up by hashing what you were given. Do **not**
put the key itself in a job's arguments: they are recorded with the execution. Hash it on your own machine, where it
never leaves your shell, and give the job only the digest:

```sh
printf 'Key: '; stty -echo; read -r KEY; stty echo; echo        # paste it; nothing is shown
HASH=$(printf '%s' "$KEY" | sha256sum | cut -d' ' -f1); unset KEY    # macOS: shasum -a 256
gcloud run jobs execute "$NAME-worker" --region "$REGION" --wait \
  "--args=^#^manage.py#shell#-c#from apps.accounts import oauth, services; from apps.accounts.models import AccessToken; t = AccessToken.objects.select_related('user').get(token_hash='$HASH'); print(t.user.email, t.name, t.status); services.revoke_token(t, t.user); t.connection_id and oauth.disconnect(t.connection, t.user)"
```

(The last statement ends the whole connection for a token that came from signing in; otherwise the assistant could
refresh it.) The `get` fails with `DoesNotExist` if no stored key matches (a mistyped or already deleted key). Then
treat the owner's account as exposed for the key's lifetime: its changes are in the audit log under the key's name
and prefix, but what it merely read is not recorded anywhere (below), so you cannot show that nothing was read.
Revoking is permanent and writes a `token.revoked` audit entry; because the service only lets an owner revoke, the
entry names the key's owner as the person who revoked it. Note in your own records that you did it.

### Seeing what a key did

Every **change** an assistant makes is in the **Audit log** (needs `audit.view`), with a "via MCP" marker, the key's
name and its first eight characters (`MCP: Laptop assistant (AbCd1234)`, the same characters the key list on **My
profile** shows after `lt_pat_`, so two keys with one name can be told apart); the search box matches either.

**What a key only looked at is not recorded anywhere.** The read tools write nothing to the audit log, the service's
log holds only the tool's name, and a person's key list shows only *when* a key was last used (at most once a
minute). A refused or failed change is not in the audit log either, because it was rolled back. So a clean audit log
does not show that a leaked key read nothing: it could have listed every loan with its contact names, emails and
phone numbers. Revoke a key you doubt, and treat what its owner could see as exposed.

The service's log has one line for every tool call, such as `INFO apps.mcp.server: MCP tool call: tool=whoami
principal=AccessToken:35 write=False error=False` (the number is the key's id; a call made by the Telegram bot reads
`principal=TelegramPrincipal:12`, the number being the linked Telegram account's id), and never an argument, a result
or a key. gunicorn's
access log leaves the query string out, so a key put in a URL by mistake is not recorded there either; **Cloud Run's
own request log does record the full URL**, so such a key is readable by whoever may read the project's logs, and
the remedy is the same as for any leaked key: revoke it.

**A key can act as fast as the rate limit allows**, and the limit is the same for reading and for changing. A stolen
or steered *Read and act* key of a staff member could approve, reject or hand over every open request, each with its
emails, in a minute or two, and a member's key could send hundreds of loan requests (each emails the Operations
Support Committee). The note or reason on a decision is emailed to the loan's contact word for word, and the
contact's address is whatever the request named, so such a key can email any text to any address from the union's own
sender. Deactivating the person stops it at once; so does switching the endpoint off, once the new setting has been
deployed.

### After restoring a backup

Whether a key is valid is stored in the database, so a restore returns the keys as they were when the backup was
taken: a key revoked afterwards works again, and so does a person deactivated afterwards (if the backup predates it).
After a restore, look at **Users** and ask people to check **My profile**.

## 16. Telegram bot

People can link their Telegram account to their Logistics Tracker account and then look things up, ask for equipment
and (if they choose, and their role allows) approve, hand over and record returns from Telegram, and they get a
Telegram copy of every notification the site emails them. The people's guide is
[`../../docs/telegram.md`](../../docs/telegram.md); the design, and what a leaked secret allows, is in
`backend/apps/telegram/AGENTS.md`. **It is optional and off until you turn it on**: with the defaults (`telegram_enabled
= false`) nothing here is active, and Terraform only creates six empty secrets.

**There are two ways to host the bot, and this section is option A: Telegram Serverless**, a relay that runs on
Telegram's own infrastructure and calls the site. **Option B**, a webhook from Telegram straight to the site, has no
relay and no third-party sandbox, and is section 17: it costs the web service holding the bot token, and a bot has
one webhook at a time, so choose one (section 17 says how to switch between them).

**Option A is two things on two platforms.**

| Part | Where it runs | What it holds |
|---|---|---|
| The bot's code (`telegram-bot/`: a thin relay, no rules, no data of people) | **Telegram Serverless**, on Telegram's own infrastructure, not on Google Cloud. Terraform does not manage it. | The gateway's address and the gateway secret, in the bot's own key-value storage (`telegram-bot/README.md`). |
| The **gateway** (`POST /api/telegram/gateway`), linking, Telegram login, and every rule about who may do what | The web service, like the rest of the site. | `TELEGRAM_GATEWAY_SECRET`, `TELEGRAM_GATEWAY_SECRET_PREVIOUS`, `TELEGRAM_OIDC_CLIENT_SECRET`. |
| **Pushing notifications** (Telegram's Bot API, `sendMessage`) | The `worker` job, in the same pass as email. | `TELEGRAM_BOT_TOKEN`. In this option nothing else holds it: the web service only queues messages (in option B the web service holds it too, section 17). |

The bot's code is deployed to Telegram, not to Cloud Run, by `.github/workflows/deploy-bot.yml`: on every push to
`main` that touches `telegram-bot/` (after the whole CI workflow), and by hand. It uses a `TGCLOUD_TOKEN` secret in a GitHub
environment named `telegram-bot` (the token the `tgcloud` command-line tool logs in with), and the deploy job is skipped,
not failed, until the repository variable `TELEGRAM_BOT_DEPLOY` is `true`. That workflow and the bot's own set-up are
written in `telegram-bot/README.md`, which is the authority for them; this section is the Google Cloud side and does not
repeat it. (The Cloud Run Deploy workflow ignores `telegram-bot/**`, and the bot's does not touch Google Cloud.)

### Settings

Terraform's inputs (`terraform/README.md`, "Telegram bot"), none of them secret, reach the service and both jobs:

| Input | Becomes | Default |
|---|---|---|
| `telegram_enabled` | `TELEGRAM_ENABLED`, the kill switch | `false` |
| `telegram_bot_username` | `TELEGRAM_BOT_USERNAME`: the bot's username from @BotFather, without the `@` (ends in `bot`), which builds the `t.me` link | blank |
| `telegram_oidc_client_id` | `TELEGRAM_OIDC_CLIENT_ID`: the Client ID of "Log in with Telegram"; blank leaves that way of linking off | blank |
| `telegram_rate_limit_per_minute` | `TELEGRAM_RATE_LIMIT_PER_MINUTE`: updates one Telegram account may send the gateway a minute | `30` |
| `telegram_secret_placeholder` | whether each of the six Telegram secrets (these four and option B's two) starts with a placeholder version | `true` |

(`telegram_webhook_enabled` is option B's and is in section 17. It stays `false` here, and then the web service holds
none of option B's secrets.) The four secrets of this option are empty containers that you fill by hand (their
values never enter Terraform, its state or git), each given to one kind of workload only:

| Secret | Environment variable | Read by | What it is |
|---|---|---|---|
| `NAME-telegram-gateway-secret` | `TELEGRAM_GATEWAY_SECRET` | the web service | The bearer secret the bot sends with every update. At least 32 random characters. |
| `NAME-telegram-gateway-secret-previous` | `TELEGRAM_GATEWAY_SECRET_PREVIOUS` | the web service | The gateway secret that was in use before, still accepted, so that a rotation has no gap. Normally holds only the placeholder. |
| `NAME-telegram-oidc-client-secret` | `TELEGRAM_OIDC_CLIENT_SECRET` | the web service | The Client Secret of "Log in with Telegram" from @BotFather. Stays a placeholder if that way of linking is not used. |
| `NAME-telegram-bot-token` | `TELEGRAM_BOT_TOKEN` | the `worker` job (and, in option B only, the web service) | The bot's API token from @BotFather. |

Each holds the public **placeholder** text as version 1 until you add a real one, which the application reads as "not
set" (it never counts as a credential): without a version Cloud Run would not start a revision that references the
secret. Unlike the Microsoft and SMTP placeholders, `telegram_secret_placeholder = false` never deletes anything (the
placeholder is left where it is and Terraform stops managing it), because the login client secret, and the previous
gateway secret except during a rotation, may never hold a real value. So there is no "set this to false once the
value is in" step, and no way to leave a secret without a version by turning it off.

### First set-up, in order

Do this once the site works (section 1 is finished) and the Terraform version that has these secrets has been
applied. Nothing before step 6 turns anything on.

1. **Create the bot.** In @BotFather: `/newbot`, a name, a username that ends in `bot`. Note the **username** and the
   **API token** (a number, a colon and a long string).
2. **Turn on Serverless for it.** In @BotFather, open the bot, **Serverless**, turn it on, and note the **CLI access
   token** under CLI Access (a different token from the API token, in the form `app<id>:<secret>`; it can replace the
   bot's code and read what the bot stores, so it is a credential, and `telegram-bot/README.md` says where it goes).
3. **Optional: Log in with Telegram.** In the @BotFather mini app, select the bot, then **Login Widget**: add the output of `terraform output -raw
   telegram_login_redirect_uri` as an Allowed URL, and note the **Client ID** and the **Client Secret** it shows.
   Leave the signing algorithm (Login Widget, Advanced) at its default, `RS256`: the application accepts `RS256` and
   `ES256` only. Skip this whole step to let people link with a code only.
4. **Make the gateway secret.** A long random value, shown once and kept in your shell for the next two steps (the
   bot needs the same value, step 8):

   ```sh
   GATEWAY_SECRET=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
   ```

5. **Put the secrets into Secret Manager.** Each value goes in on standard input, never as an argument (a command
   line is recorded and visible to other processes; the guide's other secrets are added the same way):

   ```sh
   printf '%s' "$GATEWAY_SECRET" | gcloud secrets versions add "$NAME-telegram-gateway-secret" --data-file=- --project "$PROJECT_ID"
   printf 'Bot API token: '; stty -echo; read -r TOKEN; stty echo; echo      # paste it; nothing is shown
   printf '%s' "$TOKEN" | gcloud secrets versions add "$NAME-telegram-bot-token" --data-file=- --project "$PROJECT_ID"; unset TOKEN
   printf 'Login Client Secret (leave empty to skip): '; stty -echo; read -r LOGIN; stty echo; echo
   [ -n "$LOGIN" ] && printf '%s' "$LOGIN" | gcloud secrets versions add "$NAME-telegram-oidc-client-secret" --data-file=- --project "$PROJECT_ID"; unset LOGIN
   ```

   `terraform output secret_ids` lists the names. The previous gateway secret stays as it is.
6. **Turn it on.** In `terraform.tfvars`, then `terraform apply` and run the Deploy workflow (a changed setting makes a
   revision that takes no traffic until it, section 2). The secrets are read when an instance starts, so the revision
   that takes traffic must be one created **after** step 5: check it as in section 6, "Do not assume the Deploy
   workflow replaces them".

   ```hcl
   telegram_enabled        = true
   telegram_bot_username   = "YourBotUsername"      # from step 1, no @
   telegram_oidc_client_id = "1234567890"           # from step 3; leave it out to skip Telegram login
   ```

   Until step 8 nothing calls the gateway: the bot does not know its address yet.
7. **Deploy the bot's code.** Either by the workflow (create the `telegram-bot` GitHub environment with the secret
   `TGCLOUD_TOKEN` from step 2, set the repository variable `TELEGRAM_BOT_DEPLOY` to `true`, and the next push that
   touches `telegram-bot/` deploys it), or by hand from `telegram-bot/` (`telegram-bot/README.md`, step 2).
8. **Give the bot its address and secret** (once). The bot's `configure` task stores them in the bot's own key-value
   storage: the gateway address, `terraform output -raw telegram_gateway_url`, and the value of `$GATEWAY_SECRET`.
   `telegram-bot/README.md`, step 3, has the exact command for Bash and PowerShell and why the CLI is run directly and the
   secret is not typed in the command. Then `unset GATEWAY_SECRET`; the value now lives in Secret Manager and in the
   bot's storage only (not in GitHub: it does not pass through the workflow).
9. **Check the bot.** `npx tgcloud webhook` shows where Telegram delivers the bot's updates, and should say the
   webhook is in sync with no recent delivery error. From a Telegram account that is not linked, write to the bot: it
   answers a few words pointing to the site, and the service's log has a line that starts `Telegram update handled:`
   (section 4 shows how to read it). A `401` means the bot holds a different secret from the site's; a `503` (with "has
   no secret configured" in the log), that the site has no real gateway secret yet.
10. **Try linking.** As yourself, open **My profile**, the Telegram card, and link by code or with Telegram login. Then
    make something that sends a notification and look for it in Telegram (the worker's log names a refusal;
    section 12).

### The kill switch

`telegram_enabled = false`, `terraform apply`, then the Deploy workflow. Then the gateway and Telegram login answer
`404` to everyone (as if they were not there), nothing is queued for Telegram, and the worker sends nothing (messages that
are already waiting stay waiting). People who have linked **stay linked**, and it all works again when the setting is
true and deployed. The web service only changes with the **deploy** (a changed setting makes a revision that takes no
traffic until it); the worker job takes the setting at its next execution. The bot on Telegram stays up and tells whoever
writes to it that it is switched off, at most once a minute per chat (`telegram-bot/README.md`, "Switching the bot off").

### Rotating the secrets

Cloud Run reads each secret at its newest version **when an instance starts**, so a new version reaches the web
service only when its instances are replaced (section 6 says how to be sure the Deploy workflow did that); a job
execution starts a new container, so the worker job has the newest value at its next run.

**The gateway secret, with no gap** (a routine rotation, or the bot's storage needs changing). The site accepts the
new and the old at once while the bot is changed over:

1. Make the new value (step 4 above, as `NEW`).
2. Copy the current value into the previous secret, without it ever being shown:

   ```sh
   gcloud secrets versions access latest --secret "$NAME-telegram-gateway-secret" --project "$PROJECT_ID" \
     | gcloud secrets versions add "$NAME-telegram-gateway-secret-previous" --data-file=- --project "$PROJECT_ID"
   ```

3. Add the new value as a new version of `NAME-telegram-gateway-secret` (as in step 5), and replace the web service's
   instances (the Deploy workflow, checked as in section 6). The site now accepts both.
4. Give the bot the new value: run its `configure` task again (`telegram-bot/README.md`, step 3; it takes effect on
   the next update), and check `npx tgcloud webhook` and that a message to the bot is still answered.
5. Clear the previous secret by adding a version that holds placeholder text, and replace the instances again:

   ```sh
   printf '%s' 'placeholder-not-a-secret-cleared' | gcloud secrets versions add "$NAME-telegram-gateway-secret-previous" \
     --data-file=- --project "$PROJECT_ID"
   ```

   (Anything that starts `placeholder-not-a-secret` is read as not set.) Instances of the old revision that are still
   running keep accepting the old secret until Cloud Run retires them, which can take many minutes.

**A leaked gateway secret: do not overlap.** Whoever holds it can post an update as **any linked Telegram account**
and get what that person gets at their chosen access: for nearly everyone **read only** (look things up, as far as
their role lets them see), and for people who chose *Read and act* the changes their role allows. The
confirmation the bot asks for is a record the gateway itself creates and the gateway itself accepts a press of, so
**someone with the secret can forge it as well**. What limits them is the rate limit per account
(`telegram_rate_limit_per_minute`), the audit entry on every change (marked "via Telegram"), and the notice a person
gets in their chat when their access changes. So act at once:

1. `telegram_enabled = false`, apply, and run the Deploy workflow (above). That ends it as soon as the new revision has
   the traffic.
2. Add a new gateway secret version, **and clear the previous secret** (the `placeholder-not-a-secret-cleared` command
   above): the leaked value must not stay accepted as the "previous" one.
3. Give the bot the new value (`telegram-bot/README.md`), then set `telegram_enabled = true`, apply and deploy.
4. Look in the audit log for changes made "via Telegram" since the secret could have leaked, and treat what linked
   people could see in that time as exposed: reading leaves no trace anywhere.

**The bot's CLI access token** (`TGCLOUD_TOKEN`) can replace the bot's code and read what it stores, **the gateway
secret included**. If it leaks, regenerate it in @BotFather (Serverless, CLI Access), update the GitHub environment's
secret, and treat the gateway secret as leaked too (the list above).

**The bot token.** A leaked token lets someone send messages as the bot to anyone who has started it, so revoke it at
once: in @BotFather, the bot's API Token, revoke the current token (it issues a new one and the old one stops working),
then add the new one as a new version of `NAME-telegram-bot-token`. The worker job has it at its next run (no deploy; in
option B the web service holds the token too and reads it only when an instance starts, so it needs a deploy, section 17).
Telegram answers the old token with `401`, which the outbox treats as a setup problem and not as the
message's fault: the message stays queued without spending an attempt (tried again every five minutes) and the
worker logs an ERROR naming `TELEGRAM_BOT_TOKEN`, so a new version loses nothing. To stop those ERRORs during a longer gap, switch
the bot off first (`telegram_enabled = false`, apply: the worker takes it at its next run and messages wait), then revoke,
add the version and switch it on. Holders of a bot token can also, with the Bot API in general, point the bot's webhook
at a server of their own, which would show them what people write to the bot (nothing here protects against that, and
whether Telegram Serverless does is not documented): after a leak, `npx tgcloud webhook` shows where updates go, and
`npx tgcloud webhook sync` puts it back.

**The login client secret.** Regenerate it in @BotFather (Login Widget), add the new value as a new version of
`NAME-telegram-oidc-client-secret` and replace the web service's instances. Until then "Log in with Telegram" fails;
linking with a code is unaffected.

### Unlinking someone

A person unlinks themselves on **My profile** (or with `/unlink` in the bot). An administrator (the `users.manage`
permission, and a role that does not hold more than theirs) can end anyone's link in the application (the API call is
`POST /api/v1/users/{id}/unlink-telegram/`): use it when someone has lost their Telegram account or left, or when a
link looks wrong. Unlinking cancels the messages still waiting for that chat and ends any confirmation or form in
progress. Deactivating a person ends what the bot will do for them as well, but does not unlink them. Whether someone's
access is read only or Read and act is their own choice on their profile.

### What has not been verified here

None of this has run against Telegram or Google Cloud. In particular:

- **Telegram Serverless itself.** Its runtime limits (how long an invocation may run, the timeout of an outbound
  `fetch`, whether it retries a failed delivery, whether `crypto` is available to sign requests) are not documented, and
  the relay was written to the documentation and tested only with `node --test` against stubs. How long the gateway
  takes through Cloud Run, and what the relay does with a slow or failed answer, are unobserved. A cold start of the web
  service (several seconds, section 10) may be longer than the relay is willing to wait: if the first message after a
  quiet spell gets no answer, that is the first thing to look at (and the reason to consider `min_instances = 1`).
- **Telegram login** (OpenID Connect against `oauth.telegram.org`): the application's side was tested against stubs
  made from Telegram's documentation. The Client ID and Secret under Login Widget, the Allowed URL, and the
  `telegram:bot_access` scope have not met the real thing.
- **The Bot API from Cloud Run**: `sendMessage` from the worker job, and how Telegram answers a person who has never
  opened the bot or has blocked it, were written from the documentation.
- **What revoking the API token does to the Serverless bot.** The documentation says the platform handles the bot's
  own calls for you, so it should not matter; nobody has revoked one to see.
- **The deploy workflow for the bot** (`.github/workflows/deploy-bot.yml`, the `telegram-bot` environment and the
  `TGCLOUD_TOKEN`) is written and has not run. Where the bot's own log output for a live update goes (the relay logs
  `relay: ...` lines, such as `relay: gateway status 401`), and so whether it can be read in production at all, is
  unknown (`telegram-bot/README.md`, "What has not been verified"): the site's side (Cloud Run's request log, the
  service's log) is what can be relied on.
- **The rotation steps and the placeholder behaviour in Secret Manager**: `deletion_policy = "ABANDON"` on a secret
  version is the Google provider's documented way to leave a version in place, and `terraform test` shows the module
  plans with it; nobody has applied it, or run these `gcloud` commands, against a project.

## 17. Telegram bot, option B: a webhook to the site

The same bot, hosted differently: **Telegram posts every update straight to the site** (`POST /api/telegram/webhook`),
which checks Telegram's secret token, handles the update exactly as the gateway does (who the person is, what they may
do, the confirmation taps, the rate limit, the de-duplication) and **sends the replies itself** through the Bot API.
There is no relay and no third-party sandbox, and nothing to deploy to Telegram. The people's guide is the same
([`../../docs/telegram.md`](../../docs/telegram.md)) and the design is in `backend/apps/telegram/AGENTS.md`. **It is
optional and off by default** (`telegram_webhook_enabled = false`): until you turn it on the web service holds none of
the secrets below, and nothing in section 16 changes.

### When to choose it, and what it costs

| | Option A: Telegram Serverless (section 16) | Option B: a webhook to the site (this section) |
|---|---|---|
| Where Telegram sends updates | To the relay on Telegram's infrastructure (`telegram-bot/`), which calls `POST /api/telegram/gateway`. | To `POST /api/telegram/webhook` on the web service. |
| Who sends the bot's replies | The relay, from the actions the gateway returns. | The web service, through the Bot API, once the update has been handled. |
| What proves an update came from Telegram | The gateway secret, a bearer secret the relay holds in its own storage. | The webhook secret, the secret token Telegram sends in `X-Telegram-Bot-Api-Secret-Token` (the value `telegram_webhook set` gave it). |
| Code outside this repository's deployment | The relay, in Telegram's sandbox, deployed with `tgcloud`. | None. |
| **Who holds the bot token** | **The worker job only.** | **The worker job and the web service.** |
| Who holds the secret that proves an update is Telegram's | The web service, and the relay's storage. | The web service (and Telegram, which sends it). |

**Choose B** when you would rather have no third-party code or sandbox in the path and no second deployment target.
**The price, which the owner accepted**, is that the web service, the one workload the internet reaches, now holds a
token that can send messages as the bot and re-point its webhook: stay on A if you want the token to be the worker
job's alone. **A bot has one webhook at a time**: `telegram_webhook set` replaces the one Telegram Serverless manages,
and `npx tgcloud webhook sync` (`telegram-bot/README.md`) puts that one back, so the two options are alternatives,
never both. Everything the bot can do for people, and what it may not do, is the same in both.

### Settings

One Terraform input, `telegram_webhook_enabled` (default `false`), which needs `telegram_enabled = true` (a plan refuses
it otherwise, and `telegram_enabled` stays what turns the bot on and off). It is not a setting of the application: it
decides which secrets the web service is given. With it `true` the web service (and only the web service) gets
`TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_WEBHOOK_SECRET_PREVIOUS` and `TELEGRAM_BOT_TOKEN`; with it `false` it gets none of
the three, and the plan is what it was before the option existed. The worker job keeps `TELEGRAM_BOT_TOKEN` either
way, and neither job ever holds a webhook secret (`terraform/README.md`, "Who may do what").

The two new secrets are empty containers you fill by hand, with a public placeholder as version 1 like the others
(`telegram_secret_placeholder`, section 16), whether or not the option is on:

| Secret | Environment variable | Read by | What it is |
|---|---|---|---|
| `NAME-telegram-webhook-secret` | `TELEGRAM_WEBHOOK_SECRET` | the web service, with `telegram_webhook_enabled` only | The secret token given to Telegram by `setWebhook`. 32 to 256 characters of letters, digits, `_` and `-` (Telegram's own rule: the application refuses to start with anything else). |
| `NAME-telegram-webhook-secret-previous` | `TELEGRAM_WEBHOOK_SECRET_PREVIOUS` | the web service, with `telegram_webhook_enabled` only | The webhook secret that was in use before, still accepted so that a rotation has no gap. Normally holds only the placeholder. |

`terraform output -raw telegram_webhook_url` prints the address Telegram will post to
(`PUBLIC_BASE_URL/api/telegram/webhook`), and `terraform output secret_ids` the names above.

### First set-up, in order

Do this once the site works (section 1 is finished) and the Terraform version that has these secrets has been applied.
Nothing before step 4 turns anything on. Section 16's steps 2, 4, 7, 8 and 9 (Serverless, the gateway secret, the bot's
code, its address and secret, and the check of the relay) are **not** done here.

1. **Create the bot.** As in section 16, step 1: in @BotFather, `/newbot`, a name, a username that ends in `bot`; note
   the **username** and the **API token**. (If you are moving from option A you already have both.) Optionally set up
   Log in with Telegram as in section 16, step 3; it works the same in both options.
2. **Make the webhook secret.** A long random value that uses only the characters Telegram accepts (`token_urlsafe`
   does), kept in your shell for the next step:

   ```sh
   WEBHOOK_SECRET=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
   ```

3. **Put the secrets into Secret Manager.** Each value goes in on standard input, never as an argument (a command line
   is recorded and visible to other processes):

   ```sh
   printf '%s' "$WEBHOOK_SECRET" | gcloud secrets versions add "$NAME-telegram-webhook-secret" --data-file=- --project "$PROJECT_ID"; unset WEBHOOK_SECRET
   printf 'Bot API token: '; stty -echo; read -r TOKEN; stty echo; echo      # paste it; nothing is shown
   printf '%s' "$TOKEN" | gcloud secrets versions add "$NAME-telegram-bot-token" --data-file=- --project "$PROJECT_ID"; unset TOKEN
   ```

   (The bot token is the same secret as in option A: skip its line if it already holds the real value. The login
   client secret, if you use Telegram login, is added as in section 16, step 5. The previous webhook secret stays as it
   is.)
4. **Turn it on.** In `terraform.tfvars`, then `terraform apply` and run the Deploy workflow (a changed setting makes a
   revision that takes no traffic until it, section 2). The web service reads the secrets when an instance starts, so
   the revision that takes traffic must be one created **after** step 3: check it as in section 6, "Do not assume the
   Deploy workflow replaces them".

   ```hcl
   telegram_enabled         = true
   telegram_bot_username    = "YourBotUsername"      # from step 1, no @
   telegram_webhook_enabled = true                   # the web service is now given the bot token and the webhook secrets
   telegram_oidc_client_id  = "1234567890"           # optional; leave it out to skip Telegram login
   ```

   Until step 5 nothing calls the webhook: Telegram does not know its address yet. (Do step 4 **before** step 5: the
   other way round, Telegram's first deliveries meet a site that cannot answer yet.)
5. **Register the webhook, from your own side.** `python manage.py telegram_webhook set` tells Telegram where to post
   and which secret token to send. **Run it on your own machine, or in a one-off container, with the secrets in its
   environment. It is deliberately not a Cloud Run job**: a job execution records its arguments and variables
   (section 5), so the secret would be put on record, and no job is given the webhook secret at all, so that no job can
   post as someone else. It needs `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` (read from Secret Manager into
   your shell, never typed or printed) and `PUBLIC_BASE_URL` (the site's real address, which is what the webhook
   address is built from; Telegram delivers only to `https`):

   ```sh
   export TELEGRAM_BOT_TOKEN=$(gcloud secrets versions access latest --secret "$NAME-telegram-bot-token" --project "$PROJECT_ID")
   export TELEGRAM_WEBHOOK_SECRET=$(gcloud secrets versions access latest --secret "$NAME-telegram-webhook-secret" --project "$PROJECT_ID")
   export PUBLIC_BASE_URL=$(terraform -chdir=deploy/gcp/terraform output -raw public_base_url)

   # in a container of the application image (any recent one: the image of a commit is in section 3)
   gcloud auth configure-docker "$REGION-docker.pkg.dev"
   IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$NAME/app:FULL_COMMIT_SHA"
   docker run --rm --read-only --tmpfs /tmp \
     -e SECRET_KEY=not-used-by-this-command -e PUBLIC_BASE_URL -e TELEGRAM_BOT_TOKEN -e TELEGRAM_WEBHOOK_SECRET \
     --entrypoint python "$IMAGE" manage.py telegram_webhook set

   # or, from a checkout of the repository, in the development stack's image
   docker compose run --rm --no-deps -e PUBLIC_BASE_URL -e TELEGRAM_BOT_TOKEN -e TELEGRAM_WEBHOOK_SECRET \
     api python manage.py telegram_webhook set
   ```

   (`-e NAME` with no value passes the variable from your shell without putting it on the command line. Django will
   not start without a `SECRET_KEY` and this command does not use it, so any text will do. Close the shell, or
   `unset` the two variables, afterwards.) `set` replaces whatever webhook the bot had, including the one Telegram
   Serverless manages, and says so. Add `--drop-pending` to throw away the updates Telegram has queued for the bot
   instead of delivering them. `--max-connections N` limits Telegram's simultaneous deliveries (the default, 4, is
   modest; each one is a request to the web service and holds a database connection while it is handled, section 7).
6. **Check it.** The same command with `info` instead of `set` (the same environment) asks Telegram where it delivers
   the bot's updates: it should say the webhook points at this site's `/api/telegram/webhook`, show no or few pending
   updates and `Last error: none`. Then, from a Telegram account that is not linked, write to the bot: it answers a few
   words pointing to the site, and the web service's log has a line that starts `Telegram webhook update handled:`
   (section 4 shows how to read it). A last error that says `401` means Telegram holds a different secret token from
   the site's (run `set` again with the value that is in Secret Manager now); `503` (with "has no secret configured" or
   "has no bot token to answer with" in the log) that the web service has a placeholder or does not have the secret at
   all, which is `telegram_webhook_enabled = false` or a revision created before step 3.
7. **The command list.** Telegram shows the list of commands when someone types `/` only once it is set, and it keeps the list it was given: a release that changes `dispatch.BOT_COMMANDS` does not change it by itself. From your own side, with `TELEGRAM_BOT_TOKEN` in the environment as in step 5 (and no webhook secret), run `python manage.py telegram_webhook commands set` after such a release. `commands show` reads the list back. It touches no webhook.
8. **Try linking.** As in section 16, step 10: link your own account on **My profile**, then make something that sends
   a notification and look for it in Telegram.

### Switching between Serverless and the webhook

**From A to B:** do the steps above. `telegram_webhook set` replaces the Serverless webhook, so from then on the relay
receives nothing; its code stays deployed and is harmless (leave it, or stop deploying it by setting the repository
variable `TELEGRAM_BOT_DEPLOY` to anything but `true`, `telegram-bot/README.md`). The gateway secret still opens the
gateway (`/api/telegram/gateway`), which keeps answering the relay's old secret: if you will not go back to A, clear
the gateway secret and its previous value, by adding a placeholder version to each, and deploy, and the gateway
answers `503` instead of accepting a secret nobody uses:

```sh
for SECRET in telegram-gateway-secret telegram-gateway-secret-previous; do
  printf '%s' 'placeholder-not-a-secret-cleared' | gcloud secrets versions add "$NAME-$SECRET" --data-file=- --project "$PROJECT_ID"
done
```

**From B to A:** run `npx tgcloud webhook sync` (`telegram-bot/README.md`), which points the bot's webhook back at
Serverless (a bot has one), and check it with `npx tgcloud webhook`. The relay needs the gateway address and secret in
its own storage and the site the matching gateway secret, as before (if you cleared the gateway secret when you moved to
B, make a new one and give both sides the new value: section 16, steps 4, 5 and 8). Then `telegram_webhook_enabled =
false`, `terraform apply` and a deploy take the webhook secrets and the bot token away from the web service, and the
same loop over `telegram-webhook-secret` and `telegram-webhook-secret-previous` puts a placeholder over the old webhook
values so that a leaked one stops mattering.

**What happens to updates in between.** Telegram posts to one place at a time. An update it could not deliver is kept
for a limited time (how long, and in what order they arrive, has not been observed) and delivered once an address
answers; both `telegram_webhook set` and `telegram_webhook delete` take `--drop-pending` to throw such updates away
instead (what `npx tgcloud webhook sync` does with them is in `telegram-bot/README.md`, or its own `--help`). Switching
with the new side already deployed, as the order above does, leaves no window in which a message meets an address that
cannot answer; the other order makes the first deliveries fail and be retried, and what is lost, if anything, depends on
how long Telegram keeps them.

### Rotating the webhook secret

Cloud Run reads each secret at its newest version **when an instance starts** (section 16, "Rotating the secrets"), so
a new value reaches the web service only when its instances are replaced (section 6 says how to be sure the Deploy
workflow did that). **In this order, which has no gap** (the site accepts the new secret and the old one together
while Telegram is changed over, as with the gateway secret):

1. Make the new value (step 2 above, as `NEW`).
2. Copy the current value into the previous secret, without it ever being shown:

   ```sh
   gcloud secrets versions access latest --secret "$NAME-telegram-webhook-secret" --project "$PROJECT_ID" \
     | gcloud secrets versions add "$NAME-telegram-webhook-secret-previous" --data-file=- --project "$PROJECT_ID"
   ```

3. Add the new value as a new version of `NAME-telegram-webhook-secret` (as in step 3) and replace the web service's
   instances (the Deploy workflow, checked as in section 6). The site now accepts both, and Telegram still sends the
   old one.
4. Give Telegram the new value: read `TELEGRAM_WEBHOOK_SECRET` from the secret's **new** latest version again (a shell
   that still holds the old value would put the old one back) and run `telegram_webhook set` as in step 5. Telegram
   sends the new secret token from then on. Check with `info` and a message to the bot.
5. Wait a few minutes (an update Telegram already had in flight is accepted either way), then clear the previous
   secret by adding a version that holds placeholder text, and replace the instances again:

   ```sh
   printf '%s' 'placeholder-not-a-secret-cleared' | gcloud secrets versions add "$NAME-telegram-webhook-secret-previous" \
     --data-file=- --project "$PROJECT_ID"
   ```

   (Anything that starts `placeholder-not-a-secret` is read as not set. Instances of the old revision that are still
   running keep accepting the old secret until Cloud Run retires them, which can take many minutes.)

### The kill switch

`telegram_enabled = false`, `terraform apply`, then the Deploy workflow, as in section 16. In webhook mode the site then
does nothing for an update except tell a person who writes to the bot that it is switched off (at most once a minute per
chat), nothing is queued for Telegram and the worker sends nothing; people stay linked, and it all works again when the
setting is true and deployed. **Telegram itself keeps posting** to the site while a webhook is registered. To stop
that as well, run `telegram_webhook delete` (from your own side, as in step 5): the bot then receives nothing, and
`--drop-pending` throws away what Telegram had queued. `telegram_webhook set` points it back.

### What a leaked webhook secret, or bot token, allows

- **The webhook secret** lets someone post an update to `/api/telegram/webhook` as **any linked Telegram account**, and
  get what that person gets at their chosen access: for nearly everyone **read only** (look things up), and for people
  who chose *Read and act* the changes their role allows. The confirmation tap is a record the site creates and accepts
  a press of, so **someone with the secret can forge it as well**. It is the gateway secret's twin, with one
  difference worth knowing and not worth relying on: the site's answer goes to the real person's chat through the Bot
  API, not back to whoever posted, so a forger does not read the replies, and the person sees what was done. What
  limits them is the rate limit per account (`telegram_rate_limit_per_minute`), the audit entry on every change (marked
  "via Telegram") and the notice a person gets in their chat when their access changes. **Do not overlap**: act at once.
  1. `telegram_enabled = false`, `terraform apply` and the Deploy workflow. That ends it as soon as the new revision has
     the traffic.
  2. Add a new webhook secret version (steps 2 and 3), **and clear the previous secret** (the
     `placeholder-not-a-secret-cleared` command above): the leaked value must not stay accepted as the "previous" one.
  3. `telegram_enabled = true`, `terraform apply` and a deploy (the new revision is created after step 2, so it reads
     the new secret), then `telegram_webhook set` (step 5) so that Telegram sends the new one.
  4. Look in the audit log for changes made "via Telegram" since the secret could have leaked, and treat what linked
     people could do in that time as exposed.
- **The bot token** lets someone send messages as the bot to anyone who has started it, and, with the Bot API in
  general, **point the bot's webhook at a server of their own**, which would show them everything people write to the
  bot (commands, search words, button data; not the site's replies). In this option it sits in the web service, the one
  workload the internet reaches, so a flaw that runs someone's code there would also expose it: that is the price of
  this option. Revoke it at once in @BotFather (the bot's API Token), add the new one as a new version of
  `NAME-telegram-bot-token`, and **deploy** (the web service reads it only when an instance starts; the worker job at
  its next run), then run `telegram_webhook set` with the new token and `info` to see where updates go. Until the new
  token is in the new revision the bot cannot answer anyone (a call with the revoked token is refused, `401`, and logged);
  to avoid half-answered requests during a longer gap switch the bot off first (`telegram_enabled = false`, apply, deploy),
  as section 16 says for the token.

A stolen Telegram account, a tricked person and an administrator unlinking someone are as in section 16
("Unlinking someone") and in `backend/apps/telegram/AGENTS.md`: nothing about them differs here.

### What has not been verified here

None of this has run against Telegram or Google Cloud. In particular:

- **Terraform.** `terraform test` plans the module against mock providers and shows the switch does what this section
  says (the web service holds the three secrets with it on and none with it off, the jobs never differ, the plan refuses
  it without `telegram_enabled`); nothing has been planned or applied against a project, so the new containers, their
  placeholder versions and the grants are unseen by Secret Manager.
- **Telegram's side of the webhook.** `setWebhook` with a secret token, that Telegram sends it back in
  `X-Telegram-Bot-Api-Secret-Token`, that Cloud Run passes that header on untouched (it does the same for
  `Authorization` on `/api/mcp`, which is the only evidence), how long Telegram waits for an answer (a cold start of
  the web service takes several seconds, section 10; the first message after a quiet spell is where to look), how it
  retries and in what order, and how long Telegram keeps undelivered updates, are written from its documentation and
  were tried only against stubs. `telegram_webhook set`, `info` and `delete` have never called the real Bot API.
- **The web service answering through the Bot API from Cloud Run**: the replies are sent after the update's transaction
  has committed, in the web request, so a slow Bot API makes the request slow; how slow, and what it does to the
  connection budget (section 7), is unobserved.
- **The commands in this section**: `docker run` of the application image as the operator, `gcloud secrets versions
  access` into a shell variable and the placeholder write have not been run against a project. The command was run in
  a container, without Telegram, as far as the check that it refuses a missing token or secret.
- **What revoking the bot token does to the webhook.** The Bot API ties the webhook to the bot, so it should survive;
  nobody has revoked a token to see, so run `info` after one.

## What has not been verified

None of this has met a real Google Cloud project. Be careful on the first real run, and expect to correct this
guide from what you see.

**What was checked.** The image built (`docker build -f deploy/gcp/Dockerfile .`) and run as Cloud Run runs it
(read-only file system, `/tmp` in memory, uid 10001) against a throwaway PostgreSQL (the unix-socket form that
Cloud SQL uses was checked earlier: `../../docs/verification.md`), `smoke.sh` against it (10 checks with
`SMOKE_ALSO_HEALTHZ`), the three probe paths with a `Host` that is not in `ALLOWED_HOSTS` (`/api/health`,
`/healthz` and `/api/live` answer `200`; every other path `400`) and `/api/live` still answering `200` while
the database was stopped (`/api/health` `503`), the migrate and worker jobs' exact commands,
`createsuperuser --noinput` and the `shell -c` statements in section 8, the break-glass toggle (the admin answers
`200` with `ENABLE_ADMIN=true` and `404` without), the release script's control flow against a fake `gcloud`
(`deploy/gcp/tests/release.test.sh`), the workflows with `actionlint`, the shell scripts with `shellcheck`, and the
Terraform with `fmt`, `validate` and `terraform test` against mock providers. Every `gcloud` flag in this guide was
found in the `--help` of `gcloud` 595.0.0, and the `^#^` separator syntax was accepted by its argument parser.

**What was not**, and what to watch:

- **Terraform against Google.** No `plan` or `apply` has run, so a field Google rejects, an API not yet enabled, a
  quota or an organisation policy is unknown. The first apply will find them; `terraform/README.md` lists the
  specific doubts (the Cloud Run probes' `Host`, `connector_enforcement = REQUIRED`, `final_backup_config` and
  point-in-time recovery on a shared-core tier, IAM propagation inside the 60-second pause), and whether the
  application's database user can create tables in the `public` schema of a PostgreSQL 18 database that the API
  created (section 12 has the fix if it cannot).
- **The pipeline against Google**: Workload Identity Federation with GitHub end to end, whether `roles/run.developer`
  is enough for every command the release runs, and the traffic mechanics: that `--no-traffic` with a tag really
  leaves traffic where it was once it is pinned, that `update-traffic --to-revisions` moves it, and that a Deploy
  run after a Terraform setting change makes (or finds) a revision that carries the new setting, also when it is
  run again on a commit that is already deployed.
- **A cancelled run.** `release.sh` puts traffic back when it is sent SIGINT or SIGTERM before the live check has
  passed (tested with a fake `gcloud` that signals the script, under `dash` and busybox `ash`). Whether GitHub's
  runner sends those signals to this script when a run is cancelled (it signals the step's shell, which may not
  pass them on), how long it waits before it kills the process, and what happens at the job's timeout, which is a
  kill that runs nothing, have not been observed.
- **Which address `gcloud` reports (seen, 15 Dec 2026).** It reports the hashed form (`NAME-HASH-XX.a.run.app`) in
  `status.url` and for a tag, which is not in `ALLOWED_HOSTS`: the first release's candidate smoke test failed with
  `400` for that reason, and nothing went live. `release.sh` now smoke-tests the project-number form
  (`NAME-PROJECTNUMBER.REGION.run.app`, and `TAG---` plus it for the candidate), which the service lists in its
  `run.googleapis.com/urls` annotation; both reach the same revision, and the project-number one was checked to
  answer `200` where the hashed one answered `400`. If a release ever stops with `400` again, the failure names the
  host; the fallback is the `extra_allowed_hosts` local in `settings.tf`. A browser must open `public_base_url`,
  not `service_url`, for the same reason.
- **The web service starting the worker job** (`worker_on_demand`). The application POSTs to the same `jobs:run` endpoint
  with its own Application Default Credentials (`apps/notifications/trigger.py`). That the web service's account's
  `roles/run.invoker` on the job is enough, how many seconds a started job takes to send the mail (about 5 to 15 is an
  estimate), and that the call costs a request only a fraction of a second are all unobserved. The first sign of
  trouble is a warning "Could not start the worker job" or "Starting the worker job answered 403" in the web
  service's log; the mail is not lost, the scheduled pass sends it.
- **Cloud Scheduler calling the worker job.** The Scheduler job POSTs to the Cloud Run Admin API's `jobs:run`
  endpoint with an OAuth token for its own account (`roles/run.invoker` on the job). Whether that is the right
  endpoint and scope, whether Cloud Scheduler's own service agent can mint that token with no grant from us
  (`scheduler.tf` relies on its built-in role, as Google's documentation describes, and adds nothing), and what a
  run looks like when one pass overlaps the next are all unobserved. The first sign of trouble is the worker job's
  executions list (section 1.6) staying empty or failing after a good deploy, or the Scheduler job's own log
  showing a `403` or `404`.
- **Real Cloud Storage.** Photo storage was exercised only against an in-memory bucket and `fake-gcs-server`. That
  Application Default Credentials on Cloud Run work as the library expects, that the web service's account's object
  rights are enough for upload, read and delete (and the jobs' account's for `prune_item_images`), and that the bucket's retention and versioning behave as described
  in section 9 are untested. The first photo upload after the first deploy is the test.
- **The connection pool on Cloud Run** (`database_pool_size`, section 7). It was run with real PostgreSQL connections
  under gunicorn (more threads than connections, an exhausted pool, connections terminated by the server) and the
  Cloud Run image built and passed `smoke.sh` with it on. Never observed: how Cloud Run's CPU throttling treats the
  pool's background threads, whether the Cloud SQL connector drops idle connections silently (a dead connection that
  fails fast is replaced; one that hangs would hold a request for as long as the operating system lets it), and
  what size suits real traffic. Turn it on at `database_pool_size` equal to `gunicorn_threads`, watch the logs, then lower it.
- **The Cloud SQL connection end to end.** The unix-socket form was checked against a local PostgreSQL socket, never
  against the Cloud SQL connector that Cloud Run mounts at `/cloudsql/...`: that the socket path is the one
  `DB_HOST` names, that `connector_enforcement` stays `NOT_REQUIRED` and the connection works, that TLS
  (`ssl_mode = ENCRYPTED_ONLY`) is satisfied through the connector, and that the instance's connection limits are
  what section 7 says. The first migrate job is the test.
- **The first runs of the GitHub side.** The CI and Deploy workflows and Dependabot's configuration have been read
  by `actionlint` and checked against each action's `action.yml`, but none has run on GitHub: the first CI run, the
  `id-token` request and the exchange for Google credentials, the `production` environment's rules, the path
  filter, and the first Dependabot pull requests (including whether it can read the Dockerfile's digest-pinned
  base images and the tool versions in `.github/ci-tools/Dockerfile`, and how it groups its updates) are
  unobserved; the pinned Terraform, actionlint and ShellCheck versions are read from that file by the workflow,
  and CI starts the development stack's PostgreSQL rather than a service container, none of which has run on
  GitHub either.
- **Every command in sections 3, 5, 8 and 9 that changes something in Google**: the job executions with `--args`
  (the `sh -c` and `python` commands are the job definitions' own, tested only in Docker), `gcloud sql backups
  restore` (including that the database user's password and the backup configuration come back as described, and
  `--backup-instance` from a point-in-time clone), `gcloud sql instances clone --point-in-time` on a shared-core
  tier, restoring a noncurrent photo, the Auth Proxy against an instance with a public address and no authorised
  networks, and an execution's password override being kept where section 8 says.
- **Cold-start time, memory and cost** on Cloud Run: the memory arithmetic was measured in Docker (about 840 MB at
  the worst case in a 1 GiB container), and "several seconds" for a cold start is an estimate, not a measurement.
- **The Entra side**: the redirect URI and the secret have only been exercised in development. Nor has mail through
  Amazon SES been sent from Google Cloud (the SMTP path has run against Mailpit).
- **The Telegram bot, end to end** (section 16, "What has not been verified here", and section 17, "What has not been
  verified here", have the lists): it has run only in tests against stubs, never against Telegram Serverless, Telegram
  login, the Bot API (the webhook included), or Google Cloud, and the six Telegram secrets, the placeholder behaviour
  and the rotation commands have not met Secret Manager.
- **No monitoring or alerting exists** (section 4), and no load balancer, custom-domain mapping or second region.
