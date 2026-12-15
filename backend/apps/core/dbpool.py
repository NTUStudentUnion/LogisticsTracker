"""What the application does about the database connection pool (`config/database.py`).

Without a pool (`DB_POOL_MAX_SIZE` unset, the default) nothing here does anything: no function below
is reached or each one returns at once. With a pool, three things are needed that Django does not do
by itself.

**When a connection goes back.** Django keeps one connection wrapper per thread and, with a pool,
borrows a pooled connection the first time the request needs one (a view's transaction, or its first
query) and gives it back when it *closes* the wrapper. `CONN_MAX_AGE` is 0, so that happens in
`close_old_connections`, which runs on the `request_started` and `request_finished` signals; the
latter is sent when the response is closed, which a WSGI server does after the last byte of the body
has been written. For an ordinary response that is the end of the request. For a streamed response
(the photo file) it is the end of the *transfer*, and a slow client would hold a pooled connection
for all of it while the view has long finished with the database. `release_before_streaming` gives
it back as the response leaves the middleware, which is after everything that could use the
database (the view, the session and message middleware) has run.

**What a request sees when it cannot get a connection.** Every connection is in use, or none can be
opened, for `POOL_TIMEOUT` seconds: psycopg_pool raises `PoolTimeout`, Django re-raises it as
`django.db.OperationalError` from `ensure_connection`. Left alone that is a `500` with Django's HTML
page. `busy_response` is the API's own shape, `{"detail", "code"}`, with `503` and `Retry-After`, so
the single-page app and an assistant can tell "try again in a moment" from a bug.
"""

import logging

from django.db import DEFAULT_DB_ALIAS, OperationalError, connections
from django.http import JsonResponse

logger = logging.getLogger(__name__)

# Seconds a refused client is told to wait. The pool's own wait was already ten of them, so this is
# not a promise that the pool is free again, only a polite pause before asking once more.
RETRY_AFTER_SECONDS = 5

BUSY_CODE = "service_busy"
BUSY_MESSAGE = "The service is busy right now. Wait a few seconds and try again."


def is_pool_timeout(exc: BaseException) -> bool:
    """True when `exc` is a request failing to get a pooled connection in time (or at all)."""
    from psycopg_pool import PoolTimeout

    return isinstance(exc, OperationalError) and isinstance(exc.__cause__, PoolTimeout)


def busy_response() -> JsonResponse:
    """`503` in the API's error shape, for a request that could not get a connection."""
    logger.warning("No database connection was free in time: answering 503")
    response = JsonResponse({"detail": BUSY_MESSAGE, "code": BUSY_CODE}, status=503)
    response["Retry-After"] = str(RETRY_AFTER_SECONDS)
    response["Cache-Control"] = "no-store"
    return response


def release_before_streaming(response) -> None:
    """Give this thread's pooled connection back now if the response is a stream.

    Only ever after the whole middleware chain has run (it is called from the outermost
    middleware), so no transaction is open and nothing is going to use the database again for this
    request. A no-op without a pool, for a response held in memory, and when the request never used
    the database (a static file, a probe that answers without one)."""
    if not getattr(response, "streaming", False):
        return
    connection = connections[DEFAULT_DB_ALIAS]
    if connection.connection is None or not connection.settings_dict["OPTIONS"].get("pool"):
        return
    if (
        connection.in_atomic_block
    ):  # not reachable from the middleware; closing here would roll back
        return
    connection.close()
