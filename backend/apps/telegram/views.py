"""Plain Django views: the return from Telegram login. (The gateway is in `gateway.py`.)"""

import logging

from django.conf import settings
from django.http import HttpResponseRedirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from . import oidc

logger = logging.getLogger(__name__)


def _profile(outcome: str, **query: str) -> HttpResponseRedirect:
    pairs = "&".join(f"{key}={value}" for key, value in {"telegram": outcome, **query}.items())
    return HttpResponseRedirect(f"{settings.PUBLIC_BASE_URL}/settings/profile?{pairs}")


@never_cache
@require_GET
def telegram_callback(request):
    """Where Telegram sends the browser back. Only ever redirects to the person's own Profile page,
    with a short slug naming how it went (`linked`, `mismatch`, or `error` and a `reason`); nothing
    from the query string is repeated back."""
    if not settings.TELEGRAM_ENABLED:
        return _profile("error", reason="not_set_up")
    try:
        linked = oidc.finish(request, request.GET)
    except oidc.OidcError as exc:
        logger.info("Telegram login did not complete: %s", exc.reason)
        return _profile("error", reason=exc.reason)
    return _profile("mismatch" if linked.handle == "mismatch" else "linked")
