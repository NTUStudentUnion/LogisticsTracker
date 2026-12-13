"""Middleware that is not about one feature."""

from apps.core.views import health

HEALTH_PATHS = frozenset({"/healthz", "/api/health"})


class HealthCheckMiddleware:
    """Answer the two health-check paths before anything looks at the `Host` header.

    A platform's probe does not send the site's own host name. Cloud Run documents neither the
    `Host` its startup and liveness probes carry nor whether one can be set; reports from other
    platforms show an address and port (`169.254.8.129:8080`) or none at all. Django answers a
    `Host` that is not in `ALLOWED_HOSTS` with `400` (`CommonMiddleware` is the first to ask), so a
    probe would fail on a healthy instance and the revision would never take traffic.

    The health view reads nothing from the request and returns `{"status": "ok"}` (or `503` when the
    database does not answer), so letting it answer for any `Host` exposes nothing. Every other path
    is checked exactly as before: this does not loosen `ALLOWED_HOSTS` for anything else.

    It sits straight after `WhiteNoiseMiddleware`, so the response still gets `SecurityMiddleware`'s
    headers, and before the session, `Host` and CSRF checks.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # `path_info` is the path alone: it does not look at the Host.
        if request.path_info in HEALTH_PATHS:
            return health(request)
        return self.get_response(request)
