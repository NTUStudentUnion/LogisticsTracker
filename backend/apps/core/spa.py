"""Serving the built single-page app (the SPA) from Django.

Cloud Run runs one container, so Django serves the SPA itself, next to the API. It is switched on by
`SPA_DIST_DIR` (the directory `yarn build` writes) and is **off by default**, so the dev stack (Vite
serves the app there) and the tests are unchanged. This module is the specification of how the app
is served: what Django owns, which paths are a bare 404 and which headers go on which file. Its
tests (`apps/core/tests/test_spa.py`) write the expected values out, and the Vite dev server must
answer the same probe paths (`frontend/src/lib/oauthProbes.test.ts` compares its lists with these).

How a request is routed (`SpaMiddleware`, which sits just after `CommonMiddleware`, so the `Host`
has already been checked against `ALLOWED_HOSTS` and a POST never reaches the CSRF check):

1. Paths that belong to the backend (`/api`, `/static`, `/django-admin`, `/healthz`, and the two
   OAuth discovery documents `/.well-known/oauth-protected-resource` and
   `/.well-known/oauth-authorization-server`) go on to Django untouched, so an unknown API path is
   still Django's own 404 and `/api/v1/loans` still redirects to the slash form. A new backend route
   must live under one of those prefixes (a test walks the URL configuration to make sure it does).
2. The other paths an OAuth-minded MCP client probes (`/.well-known/oauth-*`, `/authorize`, ...)
   are answered with a bare 404, and so is anything beneath `/authorize`, `/token` and `/register`
   (`/token/x` is a 404; `/tokens` is not). This server's real OAuth endpoints
   are `/oauth/authorize` (a page of the app) and `/api/oauth/*`, advertised by the two discovery
   documents; the default paths are not used, and a client that guesses them must be told "no"
   rather than be handed `index.html` with a 200 (see `docs/mcp.md`). The backend check comes
   first, which is what lets the two documents through `/.well-known/oauth-*`. Tests write the
   expected answer for each of these paths out (and the Vite dev server's copy is held to them).
3. Everything else is the SPA. A malformed path (`..`, `//`, a backslash, a control character) is a
   404. Any method but GET and HEAD is a 405. A file that is in the dist directory is served; any
   other path is `index.html` with a 200, so client-side routes and reloads work.

Design decisions (also in docs/decisions.md):

- **No WhiteNoise for the SPA.** WhiteNoise has no single-page-app fallback, adds CORS headers by
  default, redirects `/index.html`, and cannot compute a CSP from the HTML it serves. The dist
  directory is a few hundred kilobytes, so it is read into memory once at start-up: a request never
  touches the file system, a path from the client is only ever a dictionary key (so traversal is
  impossible by construction, not by checking), and nothing outside the directory can be served.
  WhiteNoise still serves `/static/` as before.
- **Compression is done at build time, never on the fly.** `deploy/gcp/precompress.mjs` writes
  `.br` and `.gz` next to each compressible file; they are found here and negotiated with
  `Accept-Encoding` (never served as URLs of their own). API responses are not compressed: they are
  small, Cloud Run does not do it for us, and compressing dynamic responses that hold secrets (the
  one-time access key) is the BREACH situation. Revisit with Django's GZipMiddleware, which
  mitigates BREACH, if bandwidth matters.
- **The CSP is computed from the built `index.html`**: the sha256 of every inline script is put in
  `script-src`, so nothing is duplicated and nothing can drift. The pre-paint theme script is the
  only inline script today (`frontend/index.html`).
- **A missing file under `/assets/` or `/brand/` is a 404**, not `index.html`. A
  catch-all fallback would answer a stale hashed chunk with HTML and a year-long `immutable`
  Cache-Control; a 404 is the honest answer and is not cached.
- **`/favicon.ico` is the union's symbol**, the very bytes of `/brand/ntusu-symbol-colour.png`
  (the icon `index.html` names) served as `image/png`, because the brand licence allows the logos
  only as they are: no `.ico` is made from it. Browsers read the page's `<link rel="icon">`, but
  crawlers and favicon services ask for `/favicon.ico` first; the shell answered it with HTML and
  a 200, and Claude showed the icon of `ntusu.org` (another site) for the connector. A real
  `favicon.ico` in the build would win; without either it is a 404, never the shell.
- Hidden files (a leading dot) and symbolic links in the directory are ignored.
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
from base64 import b64encode
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse, HttpResponseNotAllowed
from django.utils.cache import get_conditional_response
from django.utils.http import http_date, quote_etag

logger = logging.getLogger(__name__)

# Paths Django owns. Matching is case-insensitive and covers the
# prefix itself and everything beneath it.
BACKEND_PREFIXES = (
    "/api",
    "/static",
    "/django-admin",
    "/healthz",
    # The OAuth discovery documents: RFC 9728 and RFC 8414, served by apps/mcp/oauth_views.py.
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-authorization-server",
)
# Paths answered with a bare 404 because nothing here answers them (see the module docstring). The
# first two are prefixes (`/.well-known/oauth-*`, less the two documents above, which are
# backend paths and are checked first), the rest a path and anything beneath it (`/token` and
# `/token/x`; `/tokens` is not it).
NO_OAUTH_STARTS = ("/.well-known/oauth-", "/.well-known/openid-configuration")
NO_OAUTH_PATHS = ("/authorize", "/token", "/register")
# Directories of real files: a missing one is a 404, never the SPA shell.
FILE_SPACES = ("/assets/", "/brand/")
# Single files that are never the shell either: a missing one is a 404.
FILE_PATHS = ("/favicon.ico",)
# What `/favicon.ico` serves when the build has none: the icon `frontend/index.html` names (a test
# holds the two equal), as it is.
FAVICON = "/favicon.ico"
FAVICON_SOURCE = "/brand/ntusu-symbol-colour.png"

BACKEND = "backend"
NO_OAUTH = "no-oauth"
SPA = "spa"

# Refuse a directory too big to hold in memory (a sign SPA_DIST_DIR points at the wrong place).
MAX_TOTAL_BYTES = 64 * 1024 * 1024

IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}

# Encodings a precompressed file can stand for, best first.
ENCODINGS = (("br", ".br"), ("gzip", ".gz"))
PREFERENCE = {"br": 2, "gzip": 1, "": 0}


def classify(path: str) -> str:
    """Who answers this path: `BACKEND`, `NO_OAUTH` or `SPA`."""
    lowered = path.lower()
    for prefix in BACKEND_PREFIXES:
        if lowered == prefix or lowered.startswith(prefix + "/"):
            return BACKEND
    if lowered.startswith(NO_OAUTH_STARTS):
        return NO_OAUTH
    for exact in NO_OAUTH_PATHS:
        if lowered == exact or lowered.startswith(exact + "/"):
            return NO_OAUTH
    return SPA


def is_well_formed(path: str) -> bool:
    """False for a path no client should send: not absolute, a control character or backslash, an
    empty segment (`//`) or a `.` or `..` segment. One trailing slash is fine."""
    if not path.startswith("/"):
        return False
    if any(ord(char) < 0x20 or char in "\x7f\\" for char in path):
        return False
    segments = path.split("/")[1:]
    if segments[-1] == "":
        segments.pop()
    return all(segment not in ("", ".", "..") for segment in segments)


class _InlineScripts(HTMLParser):
    """Collects the text of every `<script>` that has no `src` and would be executed."""

    EXECUTABLE_TYPES = {"", "module", "text/javascript", "application/javascript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag != "script":
            return
        attributes = {name: value or "" for name, value in attrs}
        executable = attributes.get("type", "").strip().lower() in self.EXECUTABLE_TYPES
        self._text = [] if "src" not in attributes and executable else None

    def handle_data(self, data):
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._text is not None:
            self.scripts.append("".join(self._text))
        if tag == "script":
            self._text = None


def inline_script_hashes(html: str) -> list[str]:
    """Base64 sha256 of each inline script, in document order: what a CSP `'sha256-...'` source
    holds. Browsers hash the text after normalising line endings, so this does too."""
    parser = _InlineScripts()
    parser.feed(html)
    parser.close()
    hashes = []
    for script in parser.scripts:
        text = script.replace("\r\n", "\n").replace("\r", "\n")
        hashes.append(b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii"))
    return hashes


def content_security_policy(html: str) -> str:
    """The CSP for the page `html`. A test works the expected policy out for the committed
    `frontend/index.html` independently."""
    sources = " ".join(["'self'", *(f"'sha256-{digest}'" for digest in inline_script_hashes(html))])
    return (
        f"default-src 'self'; script-src {sources}; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; "
        "form-action 'self'"
    )


@dataclass(frozen=True)
class Variant:
    """One way of sending a file: as it is, or precompressed."""

    encoding: str  # "" (as it is), "br" or "gzip"
    body: bytes
    etag: str


@dataclass(frozen=True)
class Asset:
    content_type: str
    last_modified: int
    cache_control: str | None
    variants: tuple[Variant, ...]  # as-it-is first, then the compressed ones, best first


def _acceptable(accept_encoding: str) -> dict[str, float]:
    """`Accept-Encoding` as {coding: q}. A malformed q counts as 0, which is the safe reading."""
    weights: dict[str, float] = {}
    for part in accept_encoding.split(","):
        coding, _, params = part.partition(";")
        coding = coding.strip().lower()
        if not coding:
            continue
        weight = 1.0
        params = params.strip().lower().replace(" ", "")
        if params.startswith("q="):
            try:
                weight = float(params[2:])
            except ValueError:
                weight = 0.0
        weights[coding] = weight
    return weights


def choose_variant(asset: Asset, accept_encoding: str) -> Variant:
    """The variant the client prefers (RFC 9110: a coding that is not listed is refused unless `*`
    allows it, except `identity`, which is allowed unless it is refused). At equal weight the
    smaller coding wins (br, then gzip, then as-it-is). If the client refuses everything, the file
    as it is."""
    weights = _acceptable(accept_encoding)

    def weight(variant: Variant) -> float:
        coding = variant.encoding or "identity"
        if coding in weights:
            return weights[coding]
        if "*" in weights:
            return weights["*"]
        return 1.0 if coding == "identity" else 0.0

    best = max(asset.variants, key=lambda variant: (weight(variant), PREFERENCE[variant.encoding]))
    return best if weight(best) > 0 else asset.variants[0]


def _content_type(path: Path) -> str:
    return (
        CONTENT_TYPES.get(path.suffix.lower())
        or mimetypes.guess_type(path.name)[0]
        or "application/octet-stream"
    )


def _walk(root: Path):
    """Every regular, non-hidden file under `root` as (url, path). Symbolic links are skipped, so
    nothing outside the directory can be reached through it."""
    stack = [(root, "")]
    while stack:
        directory, prefix = stack.pop()
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), f"{prefix}/{entry.name}"))
                elif entry.is_file(follow_symlinks=False):
                    yield f"{prefix}/{entry.name}", Path(entry.path)


def _etag(body: bytes, encoding: str) -> str:
    digest = hashlib.sha256(body).hexdigest()[:32]
    return quote_etag(f"{digest}-{encoding}" if encoding else digest)


def _cache_control(url: str) -> str | None:
    if url.startswith("/assets/"):
        return IMMUTABLE  # content-hashed file names, so safe to keep for good
    if url.startswith("/brand/"):
        return None  # nothing here: validators only
    return REVALIDATE


class SpaSite:
    """Everything in the dist directory, read once, plus the headers every response carries."""

    def __init__(self, assets: dict[str, Asset], shell: Asset, policy: str) -> None:
        self.assets = assets
        self.shell = shell
        self.policy = policy

    @classmethod
    def load(cls, directory: str | os.PathLike) -> SpaSite:
        root = Path(directory)
        if not root.is_dir():
            raise ImproperlyConfigured(
                f"SPA_DIST_DIR is {str(directory)!r}, which is not a directory. Point it at the "
                "built single-page app (frontend/dist), or leave it empty to serve no SPA."
            )
        files = dict(_walk(root))
        if "/index.html" not in files:
            raise ImproperlyConfigured(f"SPA_DIST_DIR {str(directory)!r} has no index.html.")

        compressed: dict[str, dict[str, Path]] = {}
        for url in list(files):
            for encoding, suffix in ENCODINGS:
                stem = url.removesuffix(suffix)
                if url.endswith(suffix) and stem in files:
                    compressed.setdefault(stem, {})[encoding] = files.pop(url)

        total = 0
        assets: dict[str, Asset] = {}
        for url, path in files.items():
            body = path.read_bytes()
            total += len(body)
            variants = [Variant("", body, _etag(body, ""))]
            for encoding, _suffix in ENCODINGS:
                packed_path = compressed.get(url, {}).get(encoding)
                if packed_path is None:
                    continue
                packed = packed_path.read_bytes()
                total += len(packed)
                if len(packed) < len(body):
                    variants.append(Variant(encoding, packed, _etag(packed, encoding)))
            if total > MAX_TOTAL_BYTES:
                raise ImproperlyConfigured(
                    f"SPA_DIST_DIR {str(directory)!r} holds more than "
                    f"{MAX_TOTAL_BYTES // 1024 // 1024} MiB; it is read into memory, so it must "
                    "be the built app and nothing else."
                )
            assets[url] = Asset(
                content_type=_content_type(path),
                last_modified=int(path.stat().st_mtime),
                cache_control=_cache_control(url),
                variants=tuple(variants),
            )

        if FAVICON not in assets and FAVICON_SOURCE in assets:
            assets[FAVICON] = assets[FAVICON_SOURCE]
        shell = assets.pop("/index.html")
        try:
            policy = content_security_policy(shell.variants[0].body.decode("utf-8"))
        except UnicodeDecodeError as error:
            raise ImproperlyConfigured("index.html in SPA_DIST_DIR is not UTF-8.") from error
        logger.info(
            "Serving the single-page app from %s (%d files, %d bytes)", root, len(files), total
        )
        return cls(assets, shell, policy)

    def respond(self, request) -> HttpResponse:
        path = request.path_info
        if not is_well_formed(path):
            return HttpResponse(status=404)
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        asset = self.assets.get(path)
        if asset is None:
            if path.lower().startswith(FILE_SPACES) or path.lower() in FILE_PATHS:
                return HttpResponse(status=404)
            asset = self.shell
        return self._serve(request, asset)

    def _serve(self, request, asset: Asset) -> HttpResponse:
        variant = choose_variant(asset, request.headers.get("Accept-Encoding", ""))
        body = b"" if request.method == "HEAD" else variant.body
        response = HttpResponse(body, content_type=asset.content_type)
        response["Content-Length"] = str(len(variant.body))
        response["ETag"] = variant.etag
        response["Last-Modified"] = http_date(asset.last_modified)
        if asset.cache_control:
            response["Cache-Control"] = asset.cache_control
        if len(asset.variants) > 1:
            response["Vary"] = "Accept-Encoding"
        if variant.encoding:
            response["Content-Encoding"] = variant.encoding
        # The four security headers every file carries (the contract is written out in test_spa.py).
        response["Content-Security-Policy"] = self.policy
        response["X-Content-Type-Options"] = "nosniff"
        response["Referrer-Policy"] = "same-origin"
        response["X-Frame-Options"] = "DENY"
        return get_conditional_response(
            request, etag=variant.etag, last_modified=asset.last_modified, response=response
        )


class SpaMiddleware:
    """Serves the single-page app when `SPA_DIST_DIR` is set; see the module docstring."""

    def __init__(self, get_response):
        self.get_response = get_response
        # Read at start-up, so a missing or wrong directory stops the server rather than failing
        # requests one by one.
        self.site = SpaSite.load(settings.SPA_DIST_DIR)

    def __call__(self, request):
        kind = classify(request.path_info)
        if kind == BACKEND:
            return self.get_response(request)
        if kind == NO_OAUTH:
            return HttpResponse(status=404)
        return self.site.respond(request)
