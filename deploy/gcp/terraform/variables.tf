# Input variables. Every one has a description; the ones without a default are required.
# Copy terraform.tfvars.example to terraform.tfvars (git-ignored) and fill them in.
#
# Variables are grouped by concern, in the order of the files that use them. What is NOT a variable (the
# backup windows, the probe paths, the cleanup policies and so on) is fixed in settings.tf.

# --- Project and naming -------------------------------------------------------------------------

variable "project_id" {
  description = "The Google Cloud project ID (not the number or the display name) that holds everything. A project used for nothing else is recommended: Cloud SQL has no per-instance IAM, so \"roles/cloudsql.client\" on the project is the narrowest grant there is."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a project ID: 6 to 30 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
  }
}

variable "region" {
  description = "The region for Cloud Run, Cloud SQL, Cloud Storage, Artifact Registry and Secret Manager (for example \"asia-southeast1\"). Choose one close to the people who use the site, and one where Cloud Scheduler exists (the Scheduler job lives in the same region)."
  type        = string
  default     = "asia-southeast1"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "region must look like \"asia-southeast1\"."
  }
}

variable "name" {
  description = "The base name of everything created: the Cloud Run service is called exactly this, the jobs \"NAME-migrate\" and \"NAME-worker\", the Cloud SQL instance \"NAME-db\" (unless database_instance_name says otherwise), the service accounts \"NAME-run\", \"NAME-deploy\" and \"NAME-sched\". At most 20 characters, so that every service account ID fits Google's 30."
  type        = string
  default     = "logistics-tracker"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}[a-z0-9]$", var.name))
    error_message = "name must be 3 to 20 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
  }
}

# --- Cloud SQL for PostgreSQL -------------------------------------------------------------------

variable "database_tier" {
  description = <<-EOT
    The Cloud SQL machine type. The tier sets the instance's memory, and the memory sets PostgreSQL's
    max_connections (25 for db-f1-micro, 50 for db-g1-small, 100 from 3.75 GB), which max_instances is
    checked against (see "Database connections" in README.md).
      db-f1-micro      1 vCPU shared, 0.6 GB. The default: the cheapest. Only 25 connections, so the defaults for
                       gunicorn_workers (1), gunicorn_threads (2) and max_instances (3) are sized for it
                       (2 x 3 x 2 + 12 = 24). With 2 workers x 4 threads it carries no instance at all.
      db-g1-small      1 vCPU shared, 1.7 GB. Room for 2 instances at 2 workers x 4 threads (9 at 1 x 2).
      db-custom-1-3840 1 vCPU, 3.75 GB. The smallest dedicated-core tier: use it for anything you rely on
                       (5 instances at 2 x 4, 22 at 1 x 2).
    (Instances are counted for two revisions at once, which is what a release runs.)
    Google documents the shared-core types as "designed to provide low-cost test and development
    instances only" and does not cover them by the Cloud SQL SLA (a plan prints a warning).
    ENTERPRISE_PLUS needs a db-perf-optimized-N-* tier.
  EOT
  type        = string
  default     = "db-f1-micro"

  validation {
    condition     = can(regex("^db-[a-zA-Z0-9-]+$", var.database_tier))
    error_message = "database_tier must be a Cloud SQL tier such as \"db-g1-small\" or \"db-custom-1-3840\"."
  }
}

variable "database_instance_name" {
  description = "The name of the Cloud SQL instance. Null (the default) means \"NAME-db\", so that everything keeps one prefix; set it to give the instance a name of its own while the service, the jobs and the accounts keep theirs. Cloud SQL refuses to reuse a deleted instance's name for about a week, and the name is part of the connection string (PROJECT:REGION:INSTANCE), so changing it later replaces the instance: do not."
  type        = string
  default     = null

  validation {
    condition     = var.database_instance_name == null || can(regex("^[a-z][a-z0-9-]{0,96}[a-z0-9]$", coalesce(var.database_instance_name, "x")))
    error_message = "database_instance_name must be 2 to 98 lower-case letters, digits and hyphens, starting with a letter and not ending with a hyphen."
  }
}

variable "deletion_protection" {
  description = "Refuse to delete the Cloud SQL instance and the Cloud Run service and jobs: Terraform will not destroy them, and Cloud SQL itself refuses a deletion from the console, gcloud or the API. To tear down, set this to false and apply, then destroy (README.md, \"Teardown\")."
  type        = bool
  default     = true
}

# --- Cloud Storage (equipment photos) ----------------------------------------------------------

variable "photo_bucket_name" {
  description = "The name of the photo bucket. Bucket names are global, so the default \"PROJECT_ID-NAME-photos\" is used when this is null."
  type        = string
  default     = null

  validation {
    condition     = var.photo_bucket_name == null || can(regex("^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$", coalesce(var.photo_bucket_name, "x")))
    error_message = "photo_bucket_name must be a valid bucket name: 3 to 63 lower-case letters, digits, dots, underscores and hyphens, starting and ending with a letter or digit."
  }
}

# --- Secrets ------------------------------------------------------------------------------------

variable "smtp_secret_placeholder" {
  description = "Put a placeholder in the first version of the SMTP password secret, for the same reason as microsoft_certificate_placeholder: a revision cannot reference a secret that has no versions. Add the real SMTP password with `gcloud secrets versions add`, then set this to false and apply. Never set it to false before the real value exists. While the secret still holds the placeholder the SMTP server refuses every message, and a message is marked failed for good after six refusals (see smtp_username)."
  type        = bool
  default     = true

  validation {
    condition     = var.smtp_secret_placeholder || var.smtp_username != ""
    error_message = "smtp_secret_placeholder = false says the real SMTP password is in the secret, which only works with a user name: set smtp_username as well."
  }
}

variable "microsoft_certificate_placeholder" {
  description = "Put a placeholder in the first version of the Microsoft sign-in certificate, so that Cloud Run can start before you have added the real value (a revision cannot reference a secret that has no versions). Add the real value with `gcloud secrets versions add`, then set this to false and apply, so Terraform never recreates the placeholder as the newest version. Never set it to false before the real value exists."
  type        = bool
  default     = true
}

variable "telegram_secret_placeholder" {
  description = "Put a placeholder in the first version of each of the six Telegram secrets (the gateway secret, its previous value, the webhook secret, its previous value, the Telegram login client secret and the bot token), for the same reason as smtp_secret_placeholder: a revision cannot reference a secret that has no versions. The placeholder is public text that the application reads as \"not set\". Add the real values with `gcloud secrets versions add`. Unlike the other two switches, turning this off never deletes a version (the placeholders are abandoned, not destroyed), because some of these secrets legitimately never get a real value (the login client secret when Telegram login is not used, the two webhook secrets when the bot runs on Serverless, the two previous values outside a rotation): it only stops Terraform managing the placeholders, which is what keeps it from ever putting one back as the newest version. So it is safe to set to false at any time after the first apply."
  type        = bool
  default     = true
}

# --- Cloud Run: the web service ----------------------------------------------------------------

variable "allow_public_access" {
  description = "Let anyone on the internet reach the service (roles/run.invoker for allUsers). The application signs people in itself, with Microsoft, so this is normally true. With false only identities you grant roles/run.invoker can call it, and the Deploy workflow as shipped cannot release (its smoke tests send no identity token, so Cloud Run answers them 403): a plan warns about it, and README.md (\"Limits to know\") says why it was not built. An organization policy that restricts sharing to your own domain refuses the allUsers grant, which false gets past."
  type        = bool
  default     = true
}

variable "min_instances" {
  description = "Instances kept running when there is no traffic. 0 (the default) costs nothing idle and means the first request after a quiet spell waits for a cold start (several seconds: Django starts, then connects to the database). 1 removes that wait for the price of one instance's idle time."
  type        = number
  default     = 0

  validation {
    condition     = var.min_instances >= 0 && floor(var.min_instances) == var.min_instances
    error_message = "min_instances must be a whole number, 0 or more."
  }
}

variable "max_instances" {
  description = "The most instances Cloud Run will start, for each revision (the limit is per revision, and a release runs two at once: the one that serves and the new one, whose instances and connections overlap until Cloud Run retires the old ones). Every instance can hold gunicorn_workers x (gunicorn_threads, or database_pool_size when a pool is on and smaller) database connections, so this is limited by the Cloud SQL tier's max_connections: the plan fails if 2 x max_instances x workers x that + 2 (the jobs) + 10 (headroom) exceeds it (README.md, \"Database connections\"). 3 is what the default tier (db-f1-micro, 25 connections) carries at the default 1 worker x 2 threads."
  type        = number
  default     = 3

  validation {
    condition     = var.max_instances >= 1 && floor(var.max_instances) == var.max_instances && var.max_instances >= var.min_instances
    error_message = "max_instances must be a whole number, at least 1 and at least min_instances."
  }
}

variable "gunicorn_workers" {
  description = "Worker processes in each instance (WEB_CONCURRENCY). Each can decode one photo at a time, up to about 425 MB at the 40-megapixel limit, so this and memory move together: the plan fails if memory cannot hold them. 1 is the default because the default database tier (db-f1-micro) allows only 25 connections (see max_instances); 2 is what the image itself defaults to and was sized and tested for, and needs a bigger tier."
  type        = number
  default     = 1

  validation {
    condition     = var.gunicorn_workers >= 1 && var.gunicorn_workers <= 8 && floor(var.gunicorn_workers) == var.gunicorn_workers
    error_message = "gunicorn_workers must be a whole number from 1 to 8."
  }
}

variable "gunicorn_threads" {
  description = "Threads in each worker (GUNICORN_THREADS). Each thread serves one request at a time, so workers x threads is also the request concurrency Cloud Run is told to send an instance (2 by default; the image itself defaults to 2 x 4 = 8), which keeps Cloud Run from queueing work the instance cannot start. Without a pool (database_pool_size 0) each thread also holds a database connection of its own, which is what limits it on a small database tier; with a pool, threads may outnumber connections."
  type        = number
  default     = 2

  validation {
    condition     = var.gunicorn_threads >= 1 && var.gunicorn_threads <= 16 && floor(var.gunicorn_threads) == var.gunicorn_threads
    error_message = "gunicorn_threads must be a whole number from 1 to 16."
  }
}

variable "database_pool_size" {
  description = "The most database connections each gunicorn worker may hold (DB_POOL_MAX_SIZE, the web service only), through one connection pool per worker process that its threads share: a request borrows a connection while it needs one and gives it back, so a small database tier can serve more threads than it has connections. 0 (the default) means no pool: every thread keeps a connection of its own, which is how the service has always run, and the environment is unchanged. Setting it equal to gunicorn_threads changes no connection count and no thread can ever wait for a connection; setting it lower is what allows more threads on the same tier, and a request that finds every connection busy waits up to 10 seconds, then gets a 503 with Retry-After. The budget counts min(this, gunicorn_threads) connections for each worker, never an average, because an idle instance may keep all of them (README.md, \"Database connections\"; deploy/gcp/README.md, \"Sizing\"). Nothing about the pool has been tried on Cloud Run or Cloud SQL."
  type        = number
  default     = 0

  validation {
    condition     = var.database_pool_size >= 0 && var.database_pool_size <= 64 && floor(var.database_pool_size) == var.database_pool_size
    error_message = "database_pool_size must be a whole number from 0 (no pool) to 64."
  }
}

variable "memory" {
  description = "Memory for each web instance, for example \"2Gi\" or \"1536Mi\". 2Gi is recommended and 1Gi (what two workers' worst-case photo decoding just fits) is the least: the plan fails below what gunicorn_workers need. Uploads are held in memory too, as /tmp is an in-memory file system on Cloud Run."
  type        = string
  default     = "2Gi"

  validation {
    condition     = can(regex("^[0-9]+(Mi|Gi)$", var.memory)) && (endswith(var.memory, "Gi") ? tonumber(trimsuffix(var.memory, "Gi")) * 1024 : tonumber(trimsuffix(var.memory, "Mi"))) >= 512
    error_message = "memory must be a whole number of Mi or Gi, at least 512Mi (for example \"2Gi\")."
  }
}

# --- The public address -------------------------------------------------------------------------

variable "public_base_url" {
  description = "The address people type, with https:// and no path or trailing slash (PUBLIC_BASE_URL). Null (the default) means the service's own run.app address, which is known before the service exists (https://NAME-PROJECTNUMBER.REGION.run.app). Set it to override, for example for a load balancer's address. ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS follow it."
  type        = string
  default     = null

  validation {
    condition     = var.public_base_url == null || can(regex("^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?$", coalesce(var.public_base_url, "x")))
    error_message = "public_base_url must be an https:// address with a host name only: no port, path or trailing slash."
  }
}

variable "custom_domain" {
  description = "A domain name to serve the site on, for example \"logistics.example.edu.sg\", as the public address (unless public_base_url is set). Null means the run.app address. Setting it only changes the settings the application is given; Cloud Run does not answer for the domain until you map it: create_domain_mapping, or a load balancer (README.md, \"Custom domain\")."
  type        = string
  default     = null

  validation {
    condition     = var.custom_domain == null || can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,}$", coalesce(var.custom_domain, "x")))
    error_message = "custom_domain must be a lower-case domain name such as logistics.example.edu.sg."
  }
}

variable "create_domain_mapping" {
  description = "Create a Cloud Run domain mapping for custom_domain. Domain mappings are a preview feature of Cloud Run with limits (only some regions, extra latency, no IAP or CDN): read the notes in README.md first. The domain must already be verified for the account that runs Terraform. The DNS records to create come out as the dns_records output."
  type        = bool
  default     = false

  validation {
    condition     = !var.create_domain_mapping || var.custom_domain != null
    error_message = "create_domain_mapping needs custom_domain."
  }
}

# --- Application settings (plain environment variables) ----------------------------------------

variable "microsoft_tenant_id" {
  description = "The Entra directory (tenant) ID (MS_TENANT_ID). Not a secret. It must name your own directory: \"common\", \"organizations\" and \"consumers\" are refused, because the application refuses to start with them. Blank until the app registration exists: Microsoft sign-in stays off until the tenant ID, the client ID and the sign-in certificate are all set."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]*$", var.microsoft_tenant_id))
    error_message = "microsoft_tenant_id must be a directory ID or domain, with no spaces."
  }

  # The application refuses to start under one of these aliases (backend/config/settings.py), so a plan
  # that allowed one would create a revision that never becomes ready. Blank stays allowed: the first
  # apply has no Microsoft settings yet.
  validation {
    condition     = !contains(["common", "organizations", "consumers"], lower(trimspace(var.microsoft_tenant_id)))
    error_message = "microsoft_tenant_id must be your own directory (tenant) ID or domain, not \"common\", \"organizations\" or \"consumers\". Those let an account from any Microsoft directory sign in, and sign-in matches an invitation by the email claims in the token, which only your own directory controls (anyone could make a tenant of their own and give an account an invitee's address). The application refuses to start with them. Leave it blank until the app registration exists."
  }
}

variable "microsoft_extra_tenant_ids" {
  description = "Other Entra directories whose accounts may also sign in (MS_EXTRA_TENANT_IDS), by directory (tenant) ID; empty for none. With any listed, sign-in uses Microsoft's organizations endpoint and the application accepts a token only from microsoft_tenant_id or one of these. Set the app registration's supported account types to match (multiple Entra ID tenants, allowing only these). An account from one of these is matched to its invitation by its sign-in name only, never its mailbox address."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for id in var.microsoft_extra_tenant_ids : can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", id))])
    error_message = "microsoft_extra_tenant_ids must hold directory (tenant) IDs only, such as 00000000-0000-0000-0000-000000000000: never an alias such as \"organizations\" or a domain name. The application refuses to start otherwise."
  }

  validation {
    condition     = length(var.microsoft_extra_tenant_ids) == 0 || can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.microsoft_tenant_id))
    error_message = "microsoft_extra_tenant_ids needs microsoft_tenant_id to be your own directory (tenant) ID, not blank or a domain name. The application refuses to start otherwise."
  }
}

variable "microsoft_client_id" {
  description = "The Entra app registration's application (client) ID (MS_CLIENT_ID). Not a secret. Register the redirect URI from the microsoft_redirect_uri output on the app registration."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]*$", var.microsoft_client_id))
    error_message = "microsoft_client_id must be an application ID, with no spaces."
  }
}

# Email always goes through SMTP (EMAIL_TRANSPORT=smtp, set in cloud_run.tf): the deployment uses Amazon SES's
# SMTP interface. The Microsoft Graph transport was removed from the application on 15 Dec 2026, and with it
# the email_transport input. Sign-in is still Microsoft (the settings above).

variable "smtp_host" {
  description = "The SMTP server (SMTP_HOST). No default: the application would otherwise try its development host. For Amazon SES it is email-smtp.REGION.amazonaws.com, in the region where the sending identity is verified."
  type        = string

  validation {
    condition     = var.smtp_host != ""
    error_message = "smtp_host is required: the application sends all its email through SMTP (for Amazon SES, email-smtp.REGION.amazonaws.com)."
  }

  validation {
    condition     = can(regex("^[A-Za-z0-9.-]*$", var.smtp_host))
    error_message = "smtp_host must be a host name, with no scheme, port or spaces."
  }
}

variable "smtp_username" {
  description = "The SMTP user name (SMTP_USER). Not a secret. For Amazon SES it is the access key ID of the IAM user made for sending (the matching SMTP password goes in the secret NAME-smtp-password). Email does NOT stay off while this is blank or the secret still holds its placeholder: the application connects without logging in (or with the wrong password), the SMTP server refuses each message, and after six attempts a message is marked failed for good and is only sent again by a manual retry from the outbox. So set the user name and put the real password in the secret before anyone can use the application."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._@+-]*$", var.smtp_username))
    error_message = "smtp_username must have no spaces or unusual characters."
  }
}

variable "email_from_address" {
  description = "The sender address (EMAIL_FROM_ADDRESS): an address the SMTP service may send as (for Amazon SES, one on a verified domain or a verified address). Blank until you have one: the application then sends from its development default, which no SMTP service accepts."
  type        = string
  default     = ""

  validation {
    condition     = var.email_from_address == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.email_from_address))
    error_message = "email_from_address must be blank or an email address."
  }
}

variable "email_links" {
  description = "Link to the site in emails (EMAIL_LINKS). False writes its address out as text instead of linking it: the stopgap while the site's address is too new to be trusted and Microsoft 365 files mail that links to it as junk (deploy/gcp/README.md, \"Sending email\"). Set it back to true, apply and deploy once a test message with a link reaches an Outlook inbox."
  type        = bool
  default     = true
}

variable "initial_admin_email" {
  description = "The email address invited as the first administrator when the migrate job finds no administrator (INITIAL_ADMIN_EMAIL). That person signs in with Microsoft and invites everyone else."
  type        = string
  default     = ""

  validation {
    condition     = var.initial_admin_email == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.initial_admin_email))
    error_message = "initial_admin_email must be blank or an email address."
  }
}

variable "enable_django_admin" {
  description = "Serve the Django admin at /django-admin/ (ENABLE_ADMIN). Leave it false. It is the break-glass way back in when nobody can sign in with Microsoft and the jobs in deploy/gcp/README.md (\"If nobody can sign in\") cannot help: set it to true, apply, run the Deploy workflow so a revision with it takes traffic, create an administrator with a password, fix the problem, then set it to false and deploy again."
  type        = bool
  default     = false
}

variable "mcp_enabled" {
  description = "Serve the AI assistant endpoint at /api/mcp (MCP_ENABLED). False answers 404 to everyone; keys stay valid and work again when it is true."
  type        = bool
  default     = true
}

variable "mcp_rate_limit_per_minute" {
  description = "Requests per person per minute at /api/mcp, all of a person's access keys together (MCP_RATE_LIMIT_PER_MINUTE); 0 turns the limit off. It is counted in the database (apps/mcp/ratelimit.py), so every instance shares it and a restart does not reset it. It is a fixed one-minute window, so a burst of up to twice this figure is possible across a boundary: a backstop against a looping assistant, not a quota."
  type        = number
  default     = 120

  validation {
    condition     = var.mcp_rate_limit_per_minute >= 0 && floor(var.mcp_rate_limit_per_minute) == var.mcp_rate_limit_per_minute
    error_message = "mcp_rate_limit_per_minute must be a whole number, 0 or more."
  }
}

# The Telegram bot (apps/telegram, telegram-bot/). Its six secrets are Secret Manager containers filled by
# hand (secrets.tf); these are the plain settings, given to all three workloads, except telegram_webhook_enabled,
# which decides which secrets the web service is given.

variable "telegram_enabled" {
  description = "The Telegram bot's master switch (TELEGRAM_ENABLED). False (the default) answers 404 at the gateway (/api/telegram/gateway) and to the Telegram login, and queues and sends nothing to Telegram; people who have linked an account stay linked and it works again when this is true. Needs telegram_bot_username. It also needs the gateway secret (or, with telegram_webhook_enabled, the webhook secret) and, for notifications, the bot token to hold real values: with a secret still on its placeholder the gateway answers 503 and notifications wait in the outbox, which the log says."
  type        = bool
  default     = false

  validation {
    condition     = !var.telegram_enabled || var.telegram_bot_username != ""
    error_message = "telegram_enabled = true needs telegram_bot_username: the site builds the t.me link people start linking from with it, and shows no Telegram card without it."
  }
}

variable "telegram_bot_username" {
  description = "The bot's username from @BotFather, without the @ (TELEGRAM_BOT_USERNAME): it ends in \"bot\", and the site builds https://t.me/USERNAME?start=... from it. Not a secret. Blank until the bot exists. The rule is the one backend/config/settings.py enforces at start-up (an application that refuses its settings never becomes ready), so a plan refuses what it would refuse."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^([A-Za-z][A-Za-z0-9_]{1,28}[Bb][Oo][Tt])?$", var.telegram_bot_username))
    error_message = "telegram_bot_username must be the bot's username without the @: 5 to 32 letters, digits or underscores, starting with a letter and ending in \"bot\" (for example \"NTUSULogisticsBot\"), or blank. The application refuses to start with any other value."
  }
}

variable "telegram_oidc_client_id" {
  description = "The Client ID that @BotFather shows under Login Widget, once the site's address is registered there (TELEGRAM_OIDC_CLIENT_ID): a number. Not a secret; its Client Secret is the secret NAME-telegram-oidc-client-secret. Blank leaves \"Log in with Telegram\" off (people can still link with a code). Register the telegram_login_redirect_uri output as the allowed URL."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[0-9]*$", var.telegram_oidc_client_id))
    error_message = "telegram_oidc_client_id must be the number @BotFather shows as the Client ID (digits only), or blank."
  }
}

variable "telegram_rate_limit_per_minute" {
  description = "Updates one Telegram account may send the gateway a minute (TELEGRAM_RATE_LIMIT_PER_MINUTE); 0 turns the limit off. Counted in the database, so every instance shares it, in a fixed one-minute window (a burst of up to twice the figure is possible across a boundary): a backstop against a looping client or a stolen gateway secret, not a quota."
  type        = number
  default     = 30

  validation {
    condition     = var.telegram_rate_limit_per_minute >= 0 && floor(var.telegram_rate_limit_per_minute) == var.telegram_rate_limit_per_minute
    error_message = "telegram_rate_limit_per_minute must be a whole number, 0 or more."
  }
}

variable "telegram_webhook_enabled" {
  description = "Host the Telegram bot as a webhook straight to the site, instead of on Telegram Serverless: Telegram posts each update to POST /api/telegram/webhook (checked against the secret token it sends in the X-Telegram-Bot-Api-Secret-Token header) and the SITE sends the replies through the Bot API, so there is no relay and no third-party sandbox. THE PRICE: the web service, the one workload the internet reaches, is then given the bot token (TELEGRAM_BOT_TOKEN) as well as TELEGRAM_WEBHOOK_SECRET and TELEGRAM_WEBHOOK_SECRET_PREVIOUS, so it can send messages as the bot and re-point the webhook. False (the default) changes nothing from the Serverless set-up: the web service holds none of the three and the bot token stays in the worker job alone. This setting only decides whether the web service is given those three secrets (no job ever holds a webhook secret); telegram_enabled stays what turns the bot on and off, and this needs telegram_enabled = true. It does not register the webhook with Telegram (Terraform never holds the values): an operator runs `python manage.py telegram_webhook set` on their own side once the secrets have real values (deploy/gcp/README.md, section 17). A bot has ONE webhook at a time, so that command replaces the one Telegram Serverless manages, and `npx tgcloud webhook sync` puts it back (telegram-bot/README.md)."
  type        = bool
  default     = false

  validation {
    condition     = !var.telegram_webhook_enabled || var.telegram_enabled
    error_message = "telegram_webhook_enabled = true needs telegram_enabled = true: the webhook is only a way of hosting the bot, and telegram_enabled is what turns the bot on and off."
  }
}

# --- Monitoring -----------------------------------------------------------------------------------

variable "alert_email" {
  description = "Where alerts are emailed. Blank (the default) creates no monitoring at all. Set it and the module adds an uptime check on /api/health, an alert when the site stops answering, an alert when a worker execution fails, and an alert when an email has failed for good (monitoring.tf). Turn it on after the first deploy has worked: before that the placeholder worker image fails every scheduled run, and the custom domain may not have its certificate yet, so the alerts would only be noise."
  type        = string
  default     = ""

  validation {
    condition     = var.alert_email == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be blank or an email address."
  }
}

variable "uptime_check_host" {
  description = "The host name the uptime check asks (only used with alert_email). Null, the default, is the public address (the custom domain when there is one). While a custom domain's certificate is still being issued (up to a day), set it to the run.app host so the check does not fail for that reason, then set it back to null."
  type        = string
  default     = null

  validation {
    condition     = var.uptime_check_host == null || can(regex("^[A-Za-z0-9.-]+$", coalesce(var.uptime_check_host, "x")))
    error_message = "uptime_check_host must be a host name, with no scheme, path or port."
  }
}

# --- Cloud Run jobs and Cloud Scheduler -----------------------------------------------------------

variable "worker_schedule" {
  description = "How often Cloud Scheduler starts a worker pass, in cron format. Every minute (the default) is the shortest Scheduler allows, and is what the reminder and email delivery timing assumes. Passes may overlap; the code makes that safe."
  type        = string
  default     = "* * * * *"
}

variable "worker_schedule_enabled" {
  description = "Whether Cloud Scheduler is running the worker job. True is right once the application image is deployed. Until then the job runs the placeholder image and every execution fails (expected, harmless); set this to false for the first apply to avoid the noise, and true again after the first deploy. Forgetting to turn it back on means no email is ever sent, so the default is true."
  type        = bool
  default     = true
}

variable "worker_on_demand" {
  description = "Start the worker job as soon as the application queues an email, instead of waiting for the next scheduled pass: the web service asks Cloud Run to run the job (WORKER_TRIGGER_JOB) and the mail leaves in seconds. Grants the web service's account roles/run.invoker on the worker job only (it can start the job, not change its arguments). The scheduled pass stays as the safety net for retries, the hourly reminders and the weekly digest, so with this on, worker_schedule can be slow (for example every 15 minutes). If the call fails nothing is lost: the mail waits for the scheduled pass."
  type        = bool
  default     = false
}

# --- GitHub Actions (Workload Identity Federation) -----------------------------------------------

variable "github_repository" {
  description = "The GitHub repository whose Actions workflows may deploy, as OWNER/NAME, spelt exactly as GitHub spells it (case matters: it is compared with the repository claim in the workflow's token). Only workflows in this repository can use the deploy service account, and only under the branch and environment rules below. No default, on purpose: nothing here knows your repository."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like OWNER/NAME, with letters, digits, dots, hyphens and underscores only."
  }
}

variable "github_repository_id" {
  description = "The repository's numeric ID (`gh api repos/OWNER/NAME --jq .id`). Strongly recommended, not required: a plan warns while it is null. A name can be reused: if the repository is renamed or deleted, someone else could create one with the old name, push to its main branch and declare the environment, and then satisfy every other part of the condition. The ID never is reused, so with it set a repository that merely has the same name is refused. Null leaves the name as the only check on which repository it is (it is optional so that the bootstrap does not depend on the repository existing)."
  type        = string
  default     = null

  validation {
    condition     = var.github_repository_id == null || can(regex("^[0-9]+$", coalesce(var.github_repository_id, "x")))
    error_message = "github_repository_id must be digits only, for example 123456789. Get it with: gh api repos/OWNER/NAME --jq .id"
  }
}

variable "github_environment" {
  description = "Only jobs that declare this GitHub environment (`environment: production` in the workflow) may deploy. It is added to the branch rule, not an alternative to it: both must hold. It lets you put protections on the deployment in GitHub (required reviewers, a deployment-branch rule) and have Google enforce that they were not skipped. Null drops this rule; the branch rule (the main branch, fixed in settings.tf) stays."
  type        = string
  default     = "production"

  validation {
    condition     = var.github_environment == null || can(regex("^[A-Za-z0-9._-]+$", coalesce(var.github_environment, "x")))
    error_message = "github_environment must be an environment name with letters, digits, dots, hyphens and underscores only."
  }
}

variable "workload_identity_pool_id" {
  description = "The ID of the Workload Identity pool: 4 to 32 lower-case letters, digits and hyphens, starting and ending with a letter or digit, and not starting with gcp- (Google reserves that prefix). Pool IDs are global to the project and, once deleted, cannot be reused for 30 days (the pool can be restored instead). A second deployment of this module in the same project needs a pool ID of its own (the module creates the pool), which is why this one is still a variable while the provider ID inside it is fixed (settings.tf)."
  type        = string
  default     = "github"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,30}[a-z0-9]$", var.workload_identity_pool_id))
    error_message = "workload_identity_pool_id must be 4 to 32 characters: lower-case letters, digits and hyphens, starting and ending with a letter or digit."
  }

  validation {
    condition     = !can(regex("^gcp-", var.workload_identity_pool_id))
    error_message = "workload_identity_pool_id must not start with \"gcp-\": Google reserves that prefix for its own pools and refuses it."
  }
}

