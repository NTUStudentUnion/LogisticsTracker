"""Django serving the built single-page app (apps/core/spa.py).

`SpaMiddleware` is the specification of how the app is served: what Django owns, what is a bare 404,
which headers go on which kind of file. The expected values are written out here, so changing the
behaviour means changing a test on purpose. The Vite dev server must answer the same probe paths
(`frontend/src/lib/oauthProbes.test.ts` compares its lists with this module's).
"""

import base64
import contextlib
import gzip
import hashlib
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import Client
from django.urls import get_resolver

from apps.core import spa
from apps.core.spa import (
    BACKEND,
    BACKEND_PREFIXES,
    FAVICON_SOURCE,
    NO_OAUTH,
    NO_OAUTH_PATHS,
    NO_OAUTH_STARTS,
    SPA,
    Asset,
    SpaSite,
    Variant,
    choose_variant,
    classify,
    content_security_policy,
    inline_script_hashes,
    is_well_formed,
)

REPO = Path(__file__).resolve().parents[4]
FRONTEND_INDEX = REPO / "frontend" / "index.html"

PREPAINT = "(function () { document.documentElement.className = 'x'; })();"
INDEX = (
    "<!doctype html>\n<html><head>\n"
    f"<script>{PREPAINT}</script>\n"
    '<link rel="icon" href="/brand/logo.png">\n'
    '<script type="module" crossorigin src="/assets/index-abc123.js"></script>\n'
    '</head><body><div id="root"></div></body></html>\n'
)
SCRIPT = b"console.log('the app');\n" * 40
BRAND = bytes(range(256)) * 4
SECRET = "SECRET-OUTSIDE-THE-DIST-DIRECTORY"
MIDDLEWARE_AFTER = "django.middleware.common.CommonMiddleware"


@pytest.fixture
def dist(tmp_path):
    """A small built app, with a secret next to (not inside) it for the traversal tests."""
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "brand").mkdir()
    (root / "index.html").write_text(INDEX, encoding="utf-8")
    (root / "assets" / "index-abc123.js").write_bytes(SCRIPT)
    (root / "assets" / "index-abc123.js.gz").write_bytes(gzip.compress(SCRIPT))
    (root / "assets" / "index-abc123.js.br").write_bytes(b"BR:" + SCRIPT[:60])
    (root / "assets" / "app-def456.css").write_text("body { color: #000 }\n", encoding="utf-8")
    (root / "brand" / "logo.png").write_bytes(BRAND)
    (root / "robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    (root / ".hidden").write_text("hidden file", encoding="utf-8")
    (tmp_path / "secret.txt").write_text(SECRET, encoding="utf-8")
    # Skipped where symbolic links are not available (Windows without the privilege).
    with contextlib.suppress(OSError, NotImplementedError):
        (root / "link.txt").symlink_to(tmp_path / "secret.txt")
    return root


@pytest.fixture
def spa_client(settings, dist):
    settings.SPA_DIST_DIR = str(dist)
    middleware = list(settings.MIDDLEWARE)
    middleware.insert(middleware.index(MIDDLEWARE_AFTER) + 1, "apps.core.spa.SpaMiddleware")
    settings.MIDDLEWARE = middleware
    return Client()


def is_shell(response) -> bool:
    return response.status_code == 200 and response.content.decode() == INDEX


class TestTheShell:
    def test_the_root_is_index_html(self, spa_client):
        response = spa_client.get("/")
        assert is_shell(response)
        assert response["Content-Type"] == "text/html; charset=utf-8"

    @pytest.mark.parametrize(
        "path",
        ["/loans/42", "/loans/", "/inventory/7/edit", "/settings", "/index.html", "/.hidden"],
    )
    def test_any_other_path_is_the_shell_so_client_side_routes_and_reloads_work(
        self, spa_client, path
    ):
        assert is_shell(spa_client.get(path))

    def test_it_is_revalidated_every_time(self, spa_client):
        assert spa_client.get("/")["Cache-Control"] == "no-cache"

    def test_it_carries_the_security_headers(self, spa_client):
        response = spa_client.get("/loans/1")
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Referrer-Policy"] == "same-origin"
        assert response["X-Frame-Options"] == "DENY"
        policy = response["Content-Security-Policy"]
        assert policy == content_security_policy(INDEX)
        assert "script-src 'self' 'sha256-" in policy

    def test_the_policy_allows_exactly_the_inline_script_by_hash(self, spa_client):
        policy = spa_client.get("/")["Content-Security-Policy"]
        (digest,) = inline_script_hashes(INDEX)
        assert f"script-src 'self' 'sha256-{digest}';" in policy
        assert "unsafe-inline" not in policy.split("style-src")[0]

    def test_head_has_the_headers_and_no_body(self, spa_client):
        response = spa_client.head("/loans/1")
        assert response.status_code == 200
        assert response.content == b""
        assert response["Content-Length"] == str(len(INDEX.encode()))
        assert response["Content-Security-Policy"]

    def test_a_matching_etag_is_a_304(self, spa_client):
        etag = spa_client.get("/")["ETag"]
        response = spa_client.get("/loans/1", headers={"If-None-Match": etag})
        assert response.status_code == 304
        assert response.content == b""
        assert response["ETag"] == etag
        assert response["Cache-Control"] == "no-cache"


class TestAssets:
    def test_a_built_asset_is_cached_for_good(self, spa_client):
        response = spa_client.get("/assets/app-def456.css")
        assert response.status_code == 200
        assert response["Cache-Control"] == "public, max-age=31536000, immutable"
        assert response["Content-Type"] == "text/css; charset=utf-8"
        assert response.content == b"body { color: #000 }\n"
        assert response["ETag"] and response["Last-Modified"]

    def test_it_has_the_same_security_headers_as_the_shell(self, spa_client):
        response = spa_client.get("/assets/app-def456.css")
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["X-Frame-Options"] == "DENY"
        assert response["Content-Security-Policy"].startswith("default-src 'self'")

    def test_the_brand_files_get_validators_and_no_cache_control(self, spa_client):
        response = spa_client.get("/brand/logo.png")
        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response.content == BRAND
        assert "Cache-Control" not in response
        assert response["ETag"]

    def test_a_file_in_the_root_is_revalidated(self, spa_client):
        response = spa_client.get("/robots.txt")
        assert response.content == b"User-agent: *\n"
        assert response["Cache-Control"] == "no-cache"

    def test_a_matching_etag_is_a_304_that_keeps_the_cache_header(self, spa_client):
        first = spa_client.get("/assets/app-def456.css")
        response = spa_client.get(
            "/assets/app-def456.css", headers={"If-None-Match": first["ETag"]}
        )
        assert response.status_code == 304
        assert response["Cache-Control"] == "public, max-age=31536000, immutable"

    @pytest.mark.parametrize(
        "path", ["/assets/missing.js", "/assets/", "/brand/missing.png", "/Assets/x.js"]
    )
    def test_a_missing_file_is_a_404_never_the_shell(self, spa_client, path):
        response = spa_client.get(path)
        assert response.status_code == 404
        assert b'id="root"' not in response.content
        assert "Cache-Control" not in response


class TestTheFavicon:
    """`/favicon.ico` is the union's symbol as it is, or a 404: never the shell (crawlers and
    favicon services ask for it before reading the page; Claude showed another site's icon)."""

    @pytest.fixture
    def with_symbol(self, dist):
        (dist / FAVICON_SOURCE.lstrip("/")).write_bytes(BRAND)
        return dist

    def test_it_is_the_symbol_byte_for_byte_as_a_png(self, with_symbol, spa_client):
        response = spa_client.get("/favicon.ico")
        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response.content == BRAND
        assert response["ETag"] == spa_client.get(FAVICON_SOURCE)["ETag"]
        assert response["X-Content-Type-Options"] == "nosniff"

    def test_a_real_favicon_in_the_build_wins(self, with_symbol, spa_client):
        (with_symbol / "favicon.ico").write_bytes(b"ICO")
        response = Client().get("/favicon.ico")
        assert response.content == b"ICO"
        assert response["Content-Type"] == "image/x-icon"

    @pytest.mark.parametrize("path", ["/favicon.ico", "/FAVICON.ICO"])
    def test_without_the_symbol_it_is_a_404_never_the_shell(self, spa_client, path):
        response = spa_client.get(path)
        assert response.status_code == 404
        assert b'id="root"' not in response.content

    @pytest.mark.skipif(not FRONTEND_INDEX.exists(), reason="frontend/ is not mounted here")
    def test_it_is_the_icon_the_page_names(self):
        icons: list[str | None] = []

        class Links(HTMLParser):
            def handle_starttag(self, tag, attrs):
                named = dict(attrs)
                if tag == "link" and named.get("rel") == "icon":
                    icons.append(named.get("href"))

        parser = Links()
        parser.feed(FRONTEND_INDEX.read_text(encoding="utf-8"))
        parser.close()
        assert icons == [FAVICON_SOURCE]


class TestTheHeadersOnEveryKindOfFile:
    """The whole header contract, per kind of file: the four security headers on all of them, and
    the cache rule that differs (the shell and loose files are revalidated, hashed assets are kept
    for a year, brand files carry validators only)."""

    @pytest.mark.parametrize(
        ("path", "cache_control"),
        [
            ("/", "no-cache"),
            ("/loans/1", "no-cache"),
            ("/robots.txt", "no-cache"),
            ("/assets/app-def456.css", "public, max-age=31536000, immutable"),
            ("/assets/index-abc123.js", "public, max-age=31536000, immutable"),
            ("/brand/logo.png", None),
        ],
    )
    def test_each_kind_has_these_headers_and_no_others_of_the_set(
        self, spa_client, path, cache_control
    ):
        response = spa_client.get(path)
        assert response.status_code == 200
        (digest,) = inline_script_hashes(INDEX)
        assert response["Content-Security-Policy"] == (
            f"default-src 'self'; script-src 'self' 'sha256-{digest}'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'"
        )
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Referrer-Policy"] == "same-origin"
        assert response["X-Frame-Options"] == "DENY"
        assert response.get("Cache-Control") == cache_control
        assert response["ETag"] and response["Last-Modified"]
        assert "Access-Control-Allow-Origin" not in response


class TestCompression:
    def test_a_client_that_accepts_brotli_gets_the_brotli_file(self, spa_client):
        response = spa_client.get(
            "/assets/index-abc123.js", headers={"Accept-Encoding": "gzip, br"}
        )
        assert response["Content-Encoding"] == "br"
        assert response["Vary"] == "Accept-Encoding"
        assert response.content == b"BR:" + SCRIPT[:60]
        assert response["Content-Type"] == "text/javascript; charset=utf-8"
        assert response["Content-Length"] == str(len(response.content))

    def test_otherwise_gzip(self, spa_client):
        response = spa_client.get("/assets/index-abc123.js", headers={"Accept-Encoding": "gzip"})
        assert response["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.content) == SCRIPT

    def test_a_client_that_accepts_neither_gets_the_file_as_it_is(self, spa_client):
        for header in ("", "identity", "deflate", "br;q=0, gzip;q=0"):
            response = spa_client.get(
                "/assets/index-abc123.js", headers={"Accept-Encoding": header}
            )
            assert "Content-Encoding" not in response, header
            assert response.content == SCRIPT
            assert response["Vary"] == "Accept-Encoding"

    def test_each_representation_has_its_own_etag(self, spa_client):
        etags = {
            spa_client.get("/assets/index-abc123.js", headers={"Accept-Encoding": header})["ETag"]
            for header in ("br", "gzip", "identity")
        }
        assert len(etags) == 3

    def test_a_file_with_no_precompressed_copy_is_never_marked_as_varying(self, spa_client):
        response = spa_client.get("/assets/app-def456.css", headers={"Accept-Encoding": "br, gzip"})
        assert "Vary" not in response
        assert "Content-Encoding" not in response

    @pytest.mark.parametrize("path", ["/assets/index-abc123.js.gz", "/assets/index-abc123.js.br"])
    def test_the_precompressed_files_are_not_urls_of_their_own(self, spa_client, path):
        assert spa_client.get(path).status_code == 404

    @pytest.mark.parametrize(
        ("accept", "expected"),
        [
            ("gzip, deflate, br, zstd", "br"),
            ("gzip, br;q=0.5", "gzip"),
            ("br;q=0.4, gzip;q=0.3, identity;q=0.9", ""),
            ("*", "br"),
            ("*;q=0, gzip", "gzip"),
            ("*;q=0", ""),
            ("identity;q=0, gzip", "gzip"),
            ("identity;q=0", ""),
            ("gzip;q=banana", ""),
            ("BR", "br"),
            ("", ""),
        ],
    )
    def test_the_choice_follows_the_q_values(self, accept, expected):
        asset = Asset(
            "text/javascript",
            0,
            None,
            (Variant("", b"abc", '"a"'), Variant("br", b"b", '"b"'), Variant("gzip", b"g", '"g"')),
        )
        assert choose_variant(asset, accept).encoding == expected


@pytest.mark.django_db
class TestWhatIsNotTheSpa:
    @pytest.mark.parametrize(
        "path",
        [
            "/api/nope",
            "/api/v1/nope/",
            "/api",
            "/api/",
            "/API/v1/me/",
            "/static/nope.css",
            "/healthz/extra",
        ],
    )
    def test_backend_paths_go_to_django_and_are_never_the_shell(self, spa_client, path):
        response = spa_client.get(path)
        assert response.status_code == 404
        assert b'id="root"' not in response.content
        assert "Content-Security-Policy" not in response

    def test_the_admin_is_django_s_too(self, spa_client):
        # Whether /django-admin/ exists depends on ENABLE_ADMIN: it is a 404 or a login redirect,
        # never the shell.
        response = spa_client.get("/django-admin/")
        assert response.status_code in (302, 404)
        assert b'id="root"' not in response.content

    def test_healthz_is_django_s(self, spa_client):
        response = spa_client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_a_backend_path_without_its_slash_still_redirects_as_before(self, spa_client):
        response = spa_client.get("/api/v1/loans")
        assert response.status_code == 301
        assert response["Location"] == "/api/v1/loans/"

    def test_the_api_still_answers_json(self, spa_client):
        response = spa_client.get("/api/v1/me/")
        assert response.status_code == 401
        assert response["Content-Type"] == "application/json"

    def test_the_mcp_endpoint_is_django_s(self, spa_client):
        response = spa_client.get("/api/mcp")
        assert response.status_code == 405
        assert response["Allow"] == "POST"

    @pytest.mark.parametrize(
        "path",
        [
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/api/mcp",
            "/.well-known/oauth-authorization-server",
        ],
    )
    def test_the_oauth_discovery_documents_are_django_s(self, spa_client, path):
        response = spa_client.get(path)
        assert response.status_code == 200
        assert response["Content-Type"].startswith("application/json")
        assert b'id="root"' not in response.content
        assert "Content-Security-Policy" not in response

    @pytest.mark.parametrize(
        "path",
        [
            "/.well-known/oauth-openid",
            "/.well-known/oauth-authorization-server-extra",
            "/.well-known/openid-configuration",
            "/.well-known/OpenID-Configuration",
            "/authorize",
            "/Authorize",
            "/token",
            "/register",
            "/token/refresh",
            "/authorize/x/y",
            "/register/x",
            "/TOKEN/x",
        ],
    )
    def test_the_oauth_probe_paths_are_a_bare_404_for_every_method(self, spa_client, path):
        for method in ("get", "head", "post", "put", "delete", "options"):
            response = getattr(spa_client, method)(path)
            assert response.status_code == 404, (method, path)
            assert response.content == b""

    @pytest.mark.parametrize(
        "path",
        [
            "/.well-known/security.txt",
            "/authorized",
            "/tokens",
            "/registers",
            "/oauth/authorize",  # the consent screen is a page of the app
            "/oauth/authorize/x",
        ],
    )
    def test_look_alikes_are_still_the_shell(self, spa_client, path):
        assert is_shell(spa_client.get(path))


class TestMethods:
    @pytest.mark.parametrize("path", ["/", "/loans/1", "/assets/app-def456.css", "/brand/logo.png"])
    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete", "options", "trace"])
    def test_only_get_and_head_are_allowed(self, settings, dist, path, method):
        settings.SPA_DIST_DIR = str(dist)
        middleware = list(settings.MIDDLEWARE)
        middleware.insert(middleware.index(MIDDLEWARE_AFTER) + 1, "apps.core.spa.SpaMiddleware")
        settings.MIDDLEWARE = middleware
        # With the CSRF check on, so a 405 (not a 403) proves a POST never reaches it.
        client = Client(enforce_csrf_checks=True)
        response = getattr(client, method)(path)
        assert response.status_code == 405
        assert response["Allow"] == "GET, HEAD"


class TestHostileLooking:
    """Whatever the path, the answer comes from a dictionary of what was in the directory."""

    @pytest.mark.parametrize(
        "path",
        [
            "/../secret.txt",
            "/assets/../../secret.txt",
            "/%2e%2e/secret.txt",
            "/%2E%2E/secret.txt",
            "/assets/%2e%2e/%2e%2e/secret.txt",
            "/assets/..%2fsecret.txt",
            "/..%2fsecret.txt",
            "/assets/%2e%2e%2f%2e%2e%2fsecret.txt",
            # The test client would read a literal "//x" as a host, so the slash is encoded here;
            # `smoke.sh` and the container checks send the real thing.
            "/%2Fsecret.txt",
            "/%2F%2Fetc/passwd",
            "/loans/%2F1",
            "/assets//index-abc123.js",
            "/./assets/index-abc123.js",
            "/assets/./index-abc123.js",
            "/loans//1",
            "/a/b/../c",
            "/\\secret.txt",
            "/assets\\index-abc123.js",
            "/%5csecret.txt",
            "/%00",
            "/index.html%00.png",
            "/assets/index-abc123.js%00.png",
            "/assets/%00",
            "/%0d%0aSet-Cookie:x=1",
            "/%1f",
        ],
    )
    def test_the_secret_is_never_served_and_nothing_odd_is_answered_200(self, spa_client, path):
        response = spa_client.get(path)
        assert SECRET.encode() not in response.content
        assert response.status_code == 404
        assert b'id="root"' not in response.content

    def test_a_symlink_to_outside_the_directory_is_not_served(self, spa_client, dist):
        if not (dist / "link.txt").is_symlink():
            pytest.skip("symbolic links are not available here")
        response = spa_client.get("/link.txt")
        assert SECRET.encode() not in response.content
        assert is_shell(response)

    def test_hidden_files_are_not_served(self, spa_client):
        response = spa_client.get("/.hidden")
        assert b"hidden file" not in response.content

    def test_a_directory_is_never_listed(self, spa_client):
        assert spa_client.get("/assets/").status_code == 404
        assert spa_client.get("/brand/").status_code == 404

    def test_a_huge_path_is_just_the_shell_or_a_404(self, spa_client):
        assert is_shell(spa_client.get("/" + "a/" * 500))
        assert spa_client.get("/assets/" + "a" * 5000).status_code == 404


class TestClassify:
    @pytest.mark.parametrize(
        "path",
        [
            "/api",
            "/api/",
            "/api/v1/me/",
            "/API/V1/me/",
            "/static/admin/css/base.css",
            "/django-admin/login/",
            "/healthz",
            "/healthz/",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/api/mcp",
            "/.well-known/OAuth-Authorization-Server",
            "/.well-known/oauth-authorization-server",
        ],
    )
    def test_backend(self, path):
        assert classify(path) == BACKEND

    @pytest.mark.parametrize(
        "path",
        [
            "/.well-known/oauth-authorization-server-extra",
            "/.well-known/oauth-protected-resources",
            "/.well-known/oauth-something-else",
            "/.well-known/openid-configuration",
            "/.well-known/openid-configuration/extra",
            "/authorize",
            "/token",
            "/register",
            "/Register/",
        ],
    )
    def test_no_oauth(self, path):
        assert classify(path) == NO_OAUTH

    @pytest.mark.parametrize(
        "path",
        [
            "/",
            "/loans/1",
            "/apiary",
            "/staticky/x",
            "/healthzz",
            "/.well-known/security.txt",
            "/.well-known/oauth",
            "/authorized",
            "/tokens",
            "/registers",
            "/assets/index.js",
        ],
    )
    def test_the_spa(self, path):
        assert classify(path) == SPA

    def test_every_route_django_has_lives_under_a_backend_prefix(self):
        """A route outside the reserved prefixes would be shadowed by the SPA when it is on."""

        def routes(patterns, prefix=""):
            for pattern in patterns:
                route = prefix + str(pattern.pattern)
                if hasattr(pattern, "url_patterns"):
                    yield from routes(pattern.url_patterns, route)
                else:
                    yield route

        outside = [
            route
            for route in routes(get_resolver().url_patterns)
            if classify("/" + route.lstrip("^")) != BACKEND
        ]
        assert outside == []
        assert BACKEND_PREFIXES == (
            "/api",
            "/static",
            "/django-admin",
            "/healthz",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-authorization-server",
        )


class TestWellFormed:
    @pytest.mark.parametrize(
        "path", ["/", "/loans", "/loans/", "/a/b/c", "/assets/x-1.js", "/.well-known/x"]
    )
    def test_ordinary_paths(self, path):
        assert is_well_formed(path)

    @pytest.mark.parametrize(
        "path",
        [
            "",
            "loans",
            "//",
            "//x",
            "/a//b",
            "/..",
            "/../x",
            "/a/..",
            "/a/./b",
            "/.",
            "/a\\b",
            "/a\x00b",
            "/a\nb",
            "/a\x7fb",
        ],
    )
    def test_the_rest(self, path):
        assert not is_well_formed(path)


class TestWhoAnswersWhichPaths:
    """The routing table, written out. Django's paths go to Django, the OAuth probe paths that
    nothing here answers get a bare 404, and the rest is the app. This server's own OAuth endpoints
    live elsewhere (`/oauth/authorize` is a page of the app, the rest are under `/api/oauth/`), so
    the paths a client guesses must be told "no" and never be handed `index.html` with a 200. The
    two discovery documents sit inside `/.well-known/oauth-*`, so the backend is checked first. The
    Vite dev server answers the same set (`frontend/src/lib/oauthProbes.test.ts` reads these)."""

    def test_the_backend_prefixes_are_exactly_these(self):
        assert BACKEND_PREFIXES == (
            "/api",
            "/static",
            "/django-admin",
            "/healthz",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-authorization-server",
        )

    def test_the_bare_404_paths_are_exactly_these(self):
        assert NO_OAUTH_STARTS == ("/.well-known/oauth-", "/.well-known/openid-configuration")
        assert NO_OAUTH_PATHS == ("/authorize", "/token", "/register")

    @pytest.mark.parametrize(
        ("path", "kind"),
        [
            # What Django's backend answers ...
            ("/api/mcp", BACKEND),
            ("/api/oauth/token", BACKEND),
            ("/api/oauth/register", BACKEND),
            ("/static/x.css", BACKEND),
            ("/healthz", BACKEND),
            ("/.well-known/oauth-protected-resource", BACKEND),
            ("/.well-known/oauth-protected-resource/api/mcp", BACKEND),
            ("/.well-known/oauth-authorization-server", BACKEND),
            ("/.well-known/OAuth-Authorization-Server", BACKEND),
            # ... what is a bare 404 ...
            ("/.well-known/oauth-openid", NO_OAUTH),
            ("/.well-known/oauth-protected-resources", NO_OAUTH),
            ("/.well-known/oauth-authorization-server-extra", NO_OAUTH),
            ("/.well-known/openid-configuration", NO_OAUTH),
            ("/.well-known/openid-configuration/extra", NO_OAUTH),
            ("/authorize", NO_OAUTH),
            ("/authorize/x/y", NO_OAUTH),
            ("/Authorize/", NO_OAUTH),
            ("/token", NO_OAUTH),
            ("/token/", NO_OAUTH),
            ("/token/refresh", NO_OAUTH),
            ("/TOKEN/x", NO_OAUTH),
            ("/register", NO_OAUTH),
            ("/register/x", NO_OAUTH),
            ("/Register/a/b", NO_OAUTH),
            # ... and what is left to the app.
            ("/", SPA),
            ("/loans/42", SPA),
            ("/oauth/authorize", SPA),
            ("/settings/assistant-tutorial", SPA),
            ("/.well-known/security.txt", SPA),
            ("/.well-known/oauth", SPA),
            ("/.well-known/openid", SPA),
            ("/authorized", SPA),
            ("/tokens", SPA),
            ("/registers", SPA),
            ("/tokenize", SPA),
            ("/loans/token", SPA),
            ("/loans/authorize", SPA),
            ("/assets/register.js", SPA),
            ("/api/token", BACKEND),
        ],
    )
    def test_each_path_is_answered_by_who_it_should_be(self, path, kind):
        assert classify(path) == kind


class _AttributelessScripts(HTMLParser):
    """The text of every `<script>` with no attributes, read by the standard library's HTML parser
    (a regular expression misses end tags such as `</script >`). It is deliberately not the
    module's `_InlineScripts`, so the expected policy below is still worked out independently."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._text = [] if not attrs else None

    def handle_data(self, data):
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            if self._text is not None:
                self.scripts.append("".join(self._text))
            self._text = None


class TestTheContentSecurityPolicy:
    def test_the_directives_are_exactly_these(self):
        assert content_security_policy("<p>no script</p>") == (
            "default-src 'self'; script-src 'self'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'"
        )

    def test_the_script_hash_is_the_sha256_of_the_inline_script_in_the_committed_index_html(self):
        if not FRONTEND_INDEX.exists():
            pytest.skip("frontend/ is not mounted here (the dev api container)")
        html = FRONTEND_INDEX.read_text("utf-8")
        # Worked out here without the module's parser: the one inline script, as a browser hashes.
        collector = _AttributelessScripts()
        collector.feed(html)
        collector.close()
        (text,) = collector.scripts
        digest = base64.b64encode(
            hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).digest()
        ).decode("ascii")
        assert content_security_policy(html) == (
            f"default-src 'self'; script-src 'self' 'sha256-{digest}'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'"
        )

    def test_one_hash_per_inline_script_in_document_order(self):
        html = "<script>a()</script><script src='x.js'></script><script>b()</script>"
        first, second = inline_script_hashes(html)
        assert first != second
        assert content_security_policy(html).count("'sha256-") == 2

    def test_a_page_with_no_inline_script_allows_only_self(self):
        policy = content_security_policy("<script src='/assets/x.js'></script>")
        assert "script-src 'self';" in policy
        assert "sha256" not in policy

    def test_scripts_that_are_not_executed_or_not_inline_are_left_out(self):
        html = (
            "<script type='application/json'>{}</script>"
            "<script type='importmap'>{}</script>"
            "<script src='/x.js'>ignored()</script>"
            "<!-- <script>commented()</script> -->"
        )
        assert inline_script_hashes(html) == []

    def test_a_module_script_is_hashed(self):
        assert len(inline_script_hashes("<script type='module'>import('/x.js')</script>")) == 1

    def test_line_endings_are_normalised_as_a_browser_does(self):
        assert inline_script_hashes("<script>a\r\nb\rc\n</script>") == inline_script_hashes(
            "<script>a\nb\nc\n</script>"
        )

    def test_the_hash_is_the_known_sha256_of_the_text(self):
        # echo -n 'alert(1)' | openssl dgst -sha256 -binary | base64
        assert inline_script_hashes("<script>alert(1)</script>") == [
            "bhHHL3z2vDgxUt0W3dWQOrprscmda2Y5pLsLg4GF+pI="
        ]


class TestStartUp:
    def test_a_directory_that_does_not_exist_stops_start_up(self, tmp_path):
        with pytest.raises(ImproperlyConfigured, match="not a directory"):
            SpaSite.load(tmp_path / "nowhere")

    def test_a_directory_without_index_html_stops_start_up(self, tmp_path):
        (tmp_path / "x.js").write_text("1")
        with pytest.raises(ImproperlyConfigured, match=r"no index\.html"):
            SpaSite.load(tmp_path)

    def test_an_index_that_is_not_utf8_stops_start_up(self, tmp_path):
        (tmp_path / "index.html").write_bytes(b"\xff\xfe\x00")
        with pytest.raises(ImproperlyConfigured, match="UTF-8"):
            SpaSite.load(tmp_path)

    def test_a_directory_too_big_to_hold_in_memory_stops_start_up(self, dist, monkeypatch):
        monkeypatch.setattr(spa, "MAX_TOTAL_BYTES", 100)
        with pytest.raises(ImproperlyConfigured, match="MiB"):
            SpaSite.load(dist)

    def test_the_middleware_loads_the_directory_when_it_is_built(self, settings, tmp_path):
        settings.SPA_DIST_DIR = str(tmp_path / "nowhere")
        with pytest.raises(ImproperlyConfigured):
            spa.SpaMiddleware(lambda request: None)

    def test_a_compressed_copy_that_is_not_smaller_is_ignored(self, tmp_path):
        (tmp_path / "index.html").write_text(INDEX, encoding="utf-8")
        (tmp_path / "a.js").write_bytes(b"x" * 10)
        (tmp_path / "a.js.gz").write_bytes(b"y" * 50)
        site = SpaSite.load(tmp_path)
        assert [variant.encoding for variant in site.assets["/a.js"].variants] == [""]
