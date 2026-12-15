"""Middleware that is not about one feature."""

import re

from django.http import JsonResponse

from apps.core import dbpool
from apps.core.limits import MAX_REQUEST_BODY
from apps.core.views import health, live

# Path to view. Every one of these is answered whatever `Host` is sent (see the middleware).
PROBE_VIEWS = {
    "/healthz": health,
    "/api/health": health,
    "/api/live": live,
}
HEALTH_PATHS = frozenset(PROBE_VIEWS)


class HealthCheckMiddleware:
    """Answer the platform's probe paths before anything looks at the `Host` header.

    A platform's probe does not send the site's own host name. Cloud Run documents neither the
    `Host` its startup and liveness probes carry nor whether one can be set; reports from other
    platforms show an address and port (`169.254.8.129:8080`) or none at all. Django answers a
    `Host` that is not in `ALLOWED_HOSTS` with `400` (`CommonMiddleware` is the first to ask), so a
    probe would fail on a healthy instance: the startup probe would keep a revision from ever taking
    traffic, and a liveness probe would have Cloud Run restart a healthy instance every few minutes.

    The paths are `/healthz` and `/api/health` (the process is up and the database answers) and
    `/api/live` (the process answers; no database, which is what the liveness probe needs). The
    views read nothing from the request and return `{"status": "ok"}` (or `503` when the database
    does not answer), so letting them answer for any `Host` exposes nothing. Every other path is
    checked exactly as before: this does not loosen `ALLOWED_HOSTS` for anything else.

    It sits straight after `WhiteNoiseMiddleware`, so the response still gets `SecurityMiddleware`'s
    headers, and before the session, `Host` and CSRF checks.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # `path_info` is the path alone: it does not look at the Host.
        view = PROBE_VIEWS.get(request.path_info)
        if view is not None:
            return view(request)
        return self.get_response(request)


# Routes that bound their own body, with their own limit and error shape. This middleware leaves
# them alone: the photo upload (10 MB, `ItemImageViewSet.perform_authentication`), the assistant
# endpoint (1 MiB, JSON-RPC errors) and the OAuth protocol endpoints (16 KB, RFC 6749 errors).
OWN_LIMIT = re.compile(r"^/api/(mcp/?|oauth/.*|v1/items/\d+/images/)$")


class RequestBodyLimitMiddleware:
    """Refuse a request that declares a body over 1 MiB, before anything reads it.

    On Cloud Run gunicorn faces the internet itself, with no proxy to cap bodies, so without
    this a signed-in person could post tens of megabytes to any REST endpoint. The answer is `413`
    in the API's own error shape (`{"detail", "code"}`).

    Only the *declared* `Content-Length` is judged, which is all that can be done without reading.
    A request that declares none (chunked) is not refused here, and nothing is lost by it: Django's
    WSGI request reads no more than `CONTENT_LENGTH` bytes, so with no length the view sees an empty
    body (and answers a validation error for a write that needs one). A length that is not a number
    counts as none, as it does for Django. A body shorter than it declares is simply short.

    It sits straight after `HealthCheckMiddleware` and before the session, `Host` and CSRF checks
    (the first things that could read the body).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not OWN_LIMIT.match(request.path_info):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if length > MAX_REQUEST_BODY:
                return JsonResponse(
                    {
                        "detail": "That request is too big. The most that can be sent is 1 MB.",
                        "code": "request_too_large",
                    },
                    status=413,
                )
        return self.get_response(request)


class DatabasePoolMiddleware:
    """What the connection pool needs from the request cycle (`apps/core/dbpool.py`).

    The outermost middleware, so its code after `get_response` runs when every other middleware has
    finished with the database. It does two things, and nothing at all when there is no pool:

    * a streamed response (the photo file) gives the request's connection back to the pool before
      the body is sent, instead of holding it until the last byte has gone;
    * a view that could not get a connection within the pool's wait answers `503` in the API's own
      error shape (`process_exception` sees what a view raised, including the error from entering
      its transaction, which is where `ATOMIC_REQUESTS` first asks for a connection).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        dbpool.release_before_streaming(response)
        return response

    def process_exception(self, request, exception):
        if dbpool.is_pool_timeout(exception):
            return dbpool.busy_response()
        return None
