"""Middleware that is not about one feature."""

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
