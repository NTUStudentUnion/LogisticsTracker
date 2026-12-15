"""Gunicorn settings for the Cloud Run image (deploy/gcp/Dockerfile): `gunicorn -c` this file.

The development stack does not use it (Compose is for development only).

Everything is a default that an environment variable can change (Terraform sets them from variables),
and a value that is not a whole number in range stops start-up with a message rather than being
guessed at. The numbers are chosen from three limits; work through them again if you change any:

1. Memory. Decoding a photo is what uses memory (backend/apps/inventory/AGENTS.md, "Equipment photos"): about 75 MB for a
   worker process, plus 80 MB for a 12 megapixel phone photo and up to 200 MB (350 MB with transparency)
   for the largest picture accepted (40 megapixels). A process decodes one photo at a time
   (`apps/inventory/images.py`), so the worst case is one peak per worker, however many threads it has:

       2 workers x (75 MB + 350 MB)  =  850 MB, plus uploads held in /tmp (memory on Cloud Run) and
       the SPA files read into memory by each worker (about 1 MB)

   That fits 2 GiB with room to spare (the recommended size) and just fits 1 GiB (the least). Three
   workers would not fit 1 GiB, which is why the default is two, not the three of the Compose image.

2. Database connections. Without a pool Django keeps one connection per thread, so an instance can
   hold `workers x threads` of them (8 here), and the Cloud Run service can run `max_instances`
   instances of each revision. With `DB_POOL_MAX_SIZE` set (Terraform's `database_pool_size`) each
   worker process has one pool, shared by its threads, of at most that many connections, and an
   instance holds `workers x min(pool, threads)`. A release runs two revisions at once (the pipeline
   stages the new one beside the one that serves; the old one's instances linger, still holding their
   connections, because Django gives a connection back only when a request starts or ends on its
   thread, and a pool cannot be relied on to shrink while an instance has no CPU), so both count:

       connections = 2 revisions x max_instances x workers x connections per worker  (the web service)
                     + 2                                                 (the migrate and worker jobs)
                     + 10                                                (headroom: PostgreSQL keeps 3
                                                                          for superusers and Cloud SQL's
                                                                          own tools hold a few; not
                                                                          documented exactly)

   where the connections per worker are `threads`, or `min(pool, threads)` with a pool. It must stay
   below Cloud SQL's `max_connections` for the tier: 25 on a shared-core db-f1-micro, 50 on a
   db-g1-small, 100 for a 3.75 GB machine (Cloud SQL flags documentation, default by memory).
   At 8 a piece, `max_instances` can be at most 2 on a db-g1-small and 5 on a 3.75 GB machine, and none
   fits a db-f1-micro. Terraform's defaults are `WEB_CONCURRENCY=1` and `GUNICORN_THREADS=2` for exactly
   that reason (its default tier is a db-f1-micro: 3 instances); these defaults are the image's own, for
   anything run without Terraform. Terraform checks the budget at plan time
   (`deploy/gcp/terraform/locals.tf`). The pool is why a small tier can run more threads than it has
   connections: `deploy/gcp/README.md`, "Sizing", works the smallest tier through.

3. Cloud Run's request concurrency (the most requests it sends one instance at once) should equal
   `workers x threads`, 8, so it never queues work the instance cannot start, and scales out instead.

Why `gthread`: the app is mostly waiting for the database and for Cloud Storage, so threads give 8
requests in flight for the memory of 2 processes, and a thread waiting costs a few kilobytes, not a
process. Why not more threads: without a pool each is a database connection (limit 2) and, past the
single CPU Cloud Run gives by default, more only adds queueing.
"""

import os

DEFAULT_PORT = 8000  # what the Compose image uses; the Cloud Run image sets PORT itself (8080)


def _number(name: str, default: int, minimum: int = 1, maximum: int = 100_000) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or not minimum <= int(raw) <= maximum:
        raise RuntimeError(f"{name} must be a whole number from {minimum} to {maximum}, not {raw!r}.")
    return int(raw)


# --- Where to listen ------------------------------------------------------------------------------
# Cloud Run sends requests to 0.0.0.0:$PORT (8080 unless told otherwise); 127.0.0.1 would not do.
bind = f"0.0.0.0:{_number('PORT', DEFAULT_PORT, maximum=65535)}"  # noqa: S104 (Cloud Run needs it)

# --- Concurrency (see the module docstring for the arithmetic) -------------------------------------
workers = _number("WEB_CONCURRENCY", 2, maximum=16)
threads = _number("GUNICORN_THREADS", 4, maximum=64)
worker_class = "gthread"
# The application is imported in each worker after the fork, never in the master. A database
# connection pool (`DB_POOL_MAX_SIZE`) is created the first time a thread needs a connection, so it
# belongs to one process; with `preload_app` the import would not open a connection either, but a
# pool, its threads and its sockets must never be inherited across a fork, so this is stated and a
# test holds it.
preload_app = False

# --- Time -----------------------------------------------------------------------------------------
# A worker that has not reported in for this long is killed and replaced. The slowest legitimate
# request is a photo upload (10 MB over a slow link, then up to 40 megapixels to decode), so this is
# generous. Cloud Run's own request timeout (300 s by default) still ends a request first.
timeout = _number("GUNICORN_TIMEOUT", 120, maximum=3600)
# On SIGTERM Cloud Run allows 10 seconds before SIGKILL. Gunicorn stops taking requests, lets the
# ones in flight finish, and kills what is left after this many seconds; it must be under 10 so that
# gunicorn, not Cloud Run, ends the stragglers and exits cleanly.
graceful_timeout = _number("GUNICORN_GRACEFUL_TIMEOUT", 8, maximum=9)
# How long an idle connection from Cloud Run's front end is kept. Longer than the default 2 seconds,
# so that the front end rarely sends a request down a connection gunicorn has just closed. (Not a
# number Cloud Run documents: a defensive choice. Idle connections cost almost nothing under gthread.)
keepalive = _number("GUNICORN_KEEPALIVE", 75, minimum=1, maximum=3600)
# Replace a worker now and then, with jitter so the two never go together: a guard against slow
# memory growth after many large decodes, at the price of a start-up every thousand requests.
max_requests = 1000
max_requests_jitter = 100

# --- Proxy ----------------------------------------------------------------------------------------
# Trust X-Forwarded-Proto from whoever connects. Cloud Run's front end is the only thing that can
# reach the container, and it sets the header to https; the default (trust only 127.0.0.1) would make
# Django believe every request is plain HTTP and refuse sign-in's CSRF and Origin checks.
forwarded_allow_ips = "*"

# --- Control socket -------------------------------------------------------------------------------
# gunicorn 25 and later open a management socket (/tmp/.gunicorn/gunicorn.ctl) that lets a process
# of the same user list and resize workers. Nothing here uses it, so it is not opened: one less
# thing in /tmp, and nothing for a compromised worker to reach.
control_socket_disable = True

# --- Logs -----------------------------------------------------------------------------------------
# stdout and stderr go to Cloud Logging. The access line is gunicorn's default with one change: the
# request is the method, the path and the protocol (`%(m)s %(U)s %(H)s`), not `%(r)s`, which holds
# the query string. A client that sends its access key as `?token=...` by mistake would otherwise
# leave the key in the log.
accesslog = "-"
errorlog = "-"
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s "%(f)s" "%(a)s"'


# --- The database pool ------------------------------------------------------------------------------
# The most connections each worker's pool may hold, or 0 for none (the default). The application reads
# the same variable (backend/config/database.py); it is read here only to say, in the log, what the
# instance can hold, and to stop at once on a value the application would refuse.
pool_size = _number("DB_POOL_MAX_SIZE", 0, minimum=0, maximum=64)


def on_starting(server):
    """One line in the log saying what this instance was configured with."""
    if pool_size:
        held = workers * min(pool_size, threads)
        connections = f"up to {held} database connections, a pool of {pool_size} in each worker"
    else:
        connections = f"up to {workers * threads} database connections"
    server.log.info(
        "Cloud Run settings: %d workers x %d threads (%s), graceful stop %d s, request timeout %d s",
        workers,
        threads,
        connections,
        graceful_timeout,
        timeout,
    )
