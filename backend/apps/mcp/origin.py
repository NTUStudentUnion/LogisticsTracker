"""Which `Origin` a request to the MCP endpoint may come from.

The MCP spec asks servers to validate `Origin` so that a web page in someone's browser cannot talk
to a server that trusts the network it sits on (DNS rebinding). This endpoint authenticates with a
bearer key a page cannot read, so it is already safe from that, but a cheap second check costs
nothing and the spec requires the 403.

The rule: no `Origin` header at all is fine (a desktop client, a script or an SDK sends none; a
browser always sends one on a cross-origin POST). One that is present must be this site's own
(`PUBLIC_BASE_URL`), listed in `CSRF_TRUSTED_ORIGINS` (wildcards such as `https://*.example.com`
work as they do there), or, only while `DEBUG` is on, a loopback address on any port. It is never
compared with the request's `Host`, because that is the very header a rebinding attacker controls.
"""

from typing import NamedTuple
from urllib.parse import urlsplit

from django.conf import settings
from django.utils.http import is_same_domain

_DEFAULT_PORTS = {"http": 80, "https": 443}
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class _Origin(NamedTuple):
    scheme: str
    host: str
    port: int


def _parse(value: str) -> _Origin | None:
    """`scheme://host[:port]` as a comparable value, or None if it is anything else (a path, a
    query, credentials, another scheme, the literal string "null")."""
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    if parts.path or parts.query or parts.fragment or parts.username or parts.password:
        return None
    return _Origin(parts.scheme, parts.hostname.lower(), port or _DEFAULT_PORTS[parts.scheme])


def _matches(origin: _Origin, trusted: str) -> bool:
    pattern = _parse(trusted)
    if pattern is None or (pattern.scheme, pattern.port) != (origin.scheme, origin.port):
        return False
    if pattern.host.startswith("*."):
        # Django's own reading of a CSRF wildcard: any subdomain, and the bare domain too.
        return is_same_domain(origin.host, pattern.host[1:])
    return origin.host == pattern.host


def is_allowed(header: str | None) -> bool:
    """Whether a request carrying this `Origin` header (None if it has none) may be served."""
    if header is None:
        return True
    origin = _parse(header.strip())
    if origin is None:
        return False
    trusted = [settings.PUBLIC_BASE_URL, *settings.CSRF_TRUSTED_ORIGINS]
    if any(_matches(origin, entry) for entry in trusted):
        return True
    return bool(settings.DEBUG and origin.host in _LOOPBACK_HOSTS)
