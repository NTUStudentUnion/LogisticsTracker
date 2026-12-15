# The project's number (not its ID), which Cloud Run puts in a service's run.app address. There is no
# depends_on on the API: cloudresourcemanager is switched on by hand before the first apply (README.md,
# "Bootstrap"), and a data source that waited for google_project_service would be unknown at plan time on
# the first run, making every address, ALLOWED_HOSTS entry and plan-time check built from it unknown too.
data "google_project" "this" {
  project_id = var.project_id
}

locals {
  project_number = data.google_project.this.number

  # Names. The service is called exactly `name`; the jobs and the database add a suffix.
  service_name     = var.name
  migrate_job_name = "${var.name}-migrate"
  worker_job_name  = "${var.name}-worker"

  labels = merge({ app = var.name, managed-by = "terraform" }, local.extra_labels)
}

# --- Addresses ----------------------------------------------------------------------------------
# A Cloud Run service's address is predictable before the service exists: the service name, the
# project NUMBER and the region (https://SERVICE-PROJECTNUMBER.REGION.run.app). That is what lets
# PUBLIC_BASE_URL, ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS be set on the service without the service
# referring to its own `uri`, which would be a dependency cycle.
locals {
  default_service_host = "${local.service_name}-${local.project_number}.${var.region}.run.app"

  # The pipeline reaches a new revision, before it takes traffic, at the tag's address.
  candidate_service_host = "${local.candidate_tag}---${local.default_service_host}"

  # The address people use: an explicit one, else the custom domain, else the run.app address.
  public_base_url = trimsuffix(
    coalesce(
      var.public_base_url,
      var.custom_domain == null ? null : "https://${var.custom_domain}",
      "https://${local.default_service_host}",
    ),
    "/",
  )
  public_host = trimprefix(local.public_base_url, "https://")

  # Django answers a Host that is not listed with 400. Listed: the public address, the run.app address
  # (always: it keeps working beside a custom domain, and `gcloud run services describe` prints it),
  # the candidate tag's address (the smoke test), and anything the operator adds. Exact names rather
  # than ".run.app": nothing outside this service can reach the container with another name anyway
  # (Cloud Run routes by Host), but a list that says what it means is easier to audit.
  allowed_hosts = distinct(concat(
    [local.public_host, local.default_service_host, local.candidate_service_host],
    var.custom_domain == null ? [] : [var.custom_domain],
    local.extra_allowed_hosts,
  ))
}

# --- Sizing -------------------------------------------------------------------------------------
locals {
  # gunicorn runs `workers` processes of `threads` threads: that many requests at once, which is what
  # Cloud Run is told to send an instance (no more, so nothing queues inside the instance).
  request_concurrency = var.gunicorn_workers * var.gunicorn_threads

  memory_mb = endswith(var.memory, "Gi") ? tonumber(trimsuffix(var.memory, "Gi")) * 1024 : tonumber(trimsuffix(var.memory, "Mi"))

  # Memory the worst case needs (backend/apps/inventory/AGENTS.md, "Equipment photos"; deploy/gcp/gunicorn.conf.py): each
  # worker decodes one photo at a time, at most about 75 MB (the process) + 350 MB (a 40-megapixel
  # PNG with transparency) = 425 MB, plus every request thread may hold an upload of up to 10 MB in /tmp.
  memory_needed_mb = var.gunicorn_workers * 425 + local.request_concurrency * 10

  # Database connections the service can hold at most: every instance, every thread, of every revision
  # that can be running at once. Cloud Run's max_instance_count is per REVISION, and a release always runs
  # two: the pipeline stages the candidate beside the revision that serves, moves traffic, and the old
  # revision's instances stay up until Cloud Run retires them, which can take many minutes (so does a
  # rollback, the other way round). They keep their connections for that time: Django closes a connection
  # only when a request starts or ends on its thread (CONN_MAX_AGE is checked then), so an instance that
  # stopped getting requests still holds everything it opened. Counting one revision would let both fill
  # up at once under steady load, and the new instances would fail with "too many connections".
  overlapping_revisions = 2

  # What one gunicorn worker can hold. Without a pool (database_pool_size 0) Django gives every thread
  # a connection of its own, so a worker holds one per thread. With a pool each worker process has one
  # pool, shared by its threads, of at most database_pool_size connections: a request borrows a
  # connection while it needs one and gives it back, so a worker holds at most the pool's size, and
  # never more than its threads (a thread borrows one at a time, so a pool larger than the threads is
  # never full). It is the pool's MAXIMUM that is counted, not what it holds on average: the pool
  # shrinks in a background thread, Cloud Run gives an instance CPU only while it serves a request
  # (cpu_always_allocated is false), and an old revision's instance that has stopped getting requests
  # may keep every connection it opened until it is stopped (backend/config/database.py).
  connections_per_worker = var.database_pool_size > 0 ? min(var.database_pool_size, var.gunicorn_threads) : var.gunicorn_threads
  web_connections        = local.overlapping_revisions * var.max_instances * var.gunicorn_workers * local.connections_per_worker
  # ... plus the migrate job and one worker pass, plus headroom (PostgreSQL keeps 3 for superusers,
  # Cloud SQL's own tools hold a few, and passes of the worker may overlap).
  jobs_connections     = 2
  headroom_connections = 10
  connections_needed   = local.web_connections + local.jobs_connections + local.headroom_connections
}
