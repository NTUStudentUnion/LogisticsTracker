#!/bin/sh
# Smoke test for a running LogisticsTracker built from deploy/gcp/Dockerfile (Django serving the SPA).
#
#   deploy/gcp/smoke.sh BASE_URL        e.g. deploy/gcp/smoke.sh https://candidate---svc-123.asia-southeast1.run.app
#
# It checks the things a broken image or a broken release gets wrong, in this order, and stops at the
# first failure with a message saying what was expected and what came back (exit 1):
#
#   1. the health check answers 200 (it waits for that for up to SMOKE_WAIT_SECONDS, for a cold start)
#   2. / is index.html with the security headers Django sets (Content-Security-Policy, nosniff,
#      Referrer-Policy, X-Frame-Options) and is revalidated every time (Cache-Control: no-cache)
#   3. a deep link such as /loans/1 is the very same index.html, so a reload works
#   4. a built /assets/ file is served with the immutable one-year Cache-Control, and as brotli and
#      gzip when asked (proof that the image's precompression ran)
#   5. /api/v1/me/ is a JSON 401, not the SPA
#   6. /.well-known/oauth-authorization-server is the JSON document an assistant reads to sign in
#      (Django's, not the SPA), and the default endpoint /authorize is a plain 404 (an MCP client
#      probing there must be told so, not handed the SPA)
#   7. GET /api/mcp is a 405 with Allow: POST
#   8. an unknown API path and a missing asset are 404s, never index.html
#
# POSIX sh and curl only. Settings, all optional, from the environment:
#
#   SMOKE_HEALTH_PATH     where to ask for health (default /api/health). Not /healthz: Cloud Run
#                         reserves some paths that end in "z" and may answer them itself.
#   SMOKE_ALSO_HEALTHZ    set to 1 to also check /healthz (the Docker and Compose path); only for a
#                         target that is not behind Cloud Run's front end
#   SMOKE_WAIT_SECONDS    how long to wait for the health check to pass (default 60; 0 tries once)
#   SMOKE_TIMEOUT         seconds allowed for each request (default 20)
#   SMOKE_HEADER          one extra request header on every call, "Name: value". For a service that
#                         is not public: "Authorization: Bearer $(gcloud auth print-identity-token)".
#                         For a plain-HTTP target that Django must treat as HTTPS: "X-Forwarded-Proto: https"

set -eu

usage() {
  echo "usage: $0 BASE_URL" >&2
  exit 2
}

[ "$#" -eq 1 ] || usage
base=${1%/}
case "$base" in
  http://*|https://*) ;;
  *) echo "smoke: BASE_URL must start with http:// or https://, not '$1'" >&2; usage ;;
esac
command -v curl >/dev/null 2>&1 || { echo "smoke: curl is required" >&2; exit 2; }

health_path=${SMOKE_HEALTH_PATH:-/api/health}
wait_seconds=${SMOKE_WAIT_SECONDS:-60}
timeout=${SMOKE_TIMEOUT:-20}
extra_header=${SMOKE_HEADER:-}

tmp=$(mktemp -d)
trap 'cd / && rm -rf "$tmp"' EXIT
# Work inside it and name its files relatively. A native Windows curl under Git Bash is handed a
# literal /tmp/... when MSYS_NO_PATHCONV=1 is set (as this repository's docker notes advise) and then
# cannot write there ("curl: (23) client returned ERROR on write"); a relative name works everywhere.
cd "$tmp"
checks=0
status=""
url=""

fail() {
  echo "smoke: FAIL: $1" >&2
  [ -z "$url" ] || echo "smoke:   request: $url" >&2
  [ -z "$status" ] || echo "smoke:   status:  $status" >&2
  if [ -s headers ]; then
    echo "smoke:   response headers:" >&2
    tr -d '\r' < headers | sed 's/^/smoke:     /' >&2
  fi
  exit 1
}

pass() {
  checks=$((checks + 1))
  echo "ok   $1"
}

# fetch PATH [curl options...]: GET (or what the options say) into ./headers and ./body;
# sets $status. Redirects are not followed, so a 301 is seen as one.
fetch() {
  path=$1
  shift
  url="$base$path"
  : > headers
  : > body
  set -- -sS --max-time "$timeout" -o body -D headers -w '%{http_code}' "$@"
  if [ -n "$extra_header" ]; then
    set -- -H "$extra_header" "$@"
  fi
  status=$(curl "$@" "$url") || fail "could not reach $url (curl exit $?)"
}

# header NAME: the value of that response header from the last fetch, whatever its case ("" if absent).
header() {
  tr -d '\r' < headers | awk -v want="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" '
    {
      i = index($0, ":")
      if (i > 0 && tolower(substr($0, 1, i - 1)) == want) {
        value = substr($0, i + 1)
        sub(/^[ \t]+/, "", value)
        sub(/[ \t]+$/, "", value)
        found = value
      }
    }
    END { print found }'
}

expect_status() {
  [ "$status" = "$1" ] || fail "expected HTTP $1 but got $status"
}

expect_header() { # NAME VALUE: exactly
  actual=$(header "$1")
  [ "$actual" = "$2" ] || fail "expected header '$1: $2' but it was '$actual'"
}

expect_header_has() { # NAME TEXT: contains
  actual=$(header "$1")
  case "$actual" in
    *"$2"*) ;;
    *) fail "expected header '$1' to contain '$2' but it was '$actual'" ;;
  esac
}

expect_body_has() {
  grep -q -F -- "$1" body || fail "expected the body to contain '$1'"
}

expect_body_lacks() {
  if grep -q -F -- "$1" body; then fail "the body must not contain '$1' (it looks like the SPA)"; fi
}

# 1. Health, waiting for a cold start.
attempt=0
while :; do
  url="$base$health_path"
  : > headers
  status=$(curl -sS --max-time "$timeout" -o body -w '%{http_code}' ${extra_header:+-H "$extra_header"} "$url" 2> error) || status=000
  [ "$status" = 200 ] && break
  attempt=$((attempt + 1))
  if [ $((attempt * 2)) -gt "$wait_seconds" ]; then
    [ ! -s error ] || echo "smoke:   curl said: $(tr -d '\r' < error | tail -n 1)" >&2
    fail "$health_path did not answer 200 within ${wait_seconds}s (last status $status)"
  fi
  sleep 2
done
fetch "$health_path"
expect_status 200
expect_body_has '"status": "ok"'
pass "health check $health_path is 200 and reports ok"
if [ "${SMOKE_ALSO_HEALTHZ:-}" = 1 ]; then
  fetch /healthz
  expect_status 200
  pass "/healthz is 200"
fi

# 2. The shell and its headers.
fetch /
expect_status 200
expect_header_has Content-Type "text/html"
expect_body_has '<div id="root">'
expect_header_has Content-Security-Policy "default-src 'self'"
expect_header_has Content-Security-Policy "script-src 'self' 'sha256-"
expect_header_has Content-Security-Policy "frame-ancestors 'none'"
expect_header X-Content-Type-Options nosniff
expect_header Referrer-Policy same-origin
expect_header X-Frame-Options DENY
expect_header Cache-Control no-cache
pass "/ is index.html with the Content-Security-Policy, nosniff, Referrer-Policy and X-Frame-Options headers, revalidated"
cp body index.html

# 3. A deep link is the same page.
fetch /loans/1
expect_status 200
cmp -s body index.html || fail "/loans/1 is not byte for byte the same as /"
expect_header_has Content-Security-Policy "script-src 'self' 'sha256-"
pass "a deep link (/loans/1) is the same index.html"

# 4. A built asset: immutable, and precompressed.
asset=$(sed -n 's/.*src="\(\/assets\/[^"]*\)".*/\1/p' index.html | head -n 1)
[ -n "$asset" ] || fail "index.html does not reference a /assets/ script, so there is nothing to check"
fetch "$asset"
expect_status 200
expect_header Cache-Control "public, max-age=31536000, immutable"
expect_header_has Content-Type "javascript"
[ -s body ] || fail "$asset came back empty"
pass "$asset is served with the immutable one-year Cache-Control"
for coding in br gzip; do
  fetch "$asset" -H "Accept-Encoding: $coding"
  expect_status 200
  expect_header Content-Encoding "$coding"
  expect_header_has Vary "Accept-Encoding"
  expect_header Cache-Control "public, max-age=31536000, immutable"
done
pass "$asset is served as brotli and as gzip when asked"

# 5. The API answers JSON, not the SPA.
fetch /api/v1/me/
expect_status 401
expect_header_has Content-Type "application/json"
expect_body_has '"detail"'
expect_body_lacks '<div id="root">'
pass "/api/v1/me/ is a JSON 401"

# 6. OAuth: the discovery document is Django's JSON, and the default endpoint paths are not the SPA.
fetch /.well-known/oauth-authorization-server
expect_status 200
expect_header_has Content-Type "application/json"
expect_body_has '"registration_endpoint"'
expect_body_lacks '<div id="root">'
fetch /authorize
expect_status 404
expect_body_lacks '<div id="root">'
pass "/.well-known/oauth-authorization-server is the OAuth document, and /authorize is a 404"

# 7. MCP is POST only.
fetch /api/mcp
expect_status 405
expect_header Allow POST
pass "GET /api/mcp is a 405 with Allow: POST"

# 8. Unknown things are not the SPA.
fetch /api/v1/no-such-endpoint/
expect_status 404
expect_body_lacks '<div id="root">'
fetch /assets/no-such-file.js
expect_status 404
expect_body_lacks '<div id="root">'
pass "an unknown API path and a missing asset are 404s, not index.html"

echo "smoke: all $checks checks passed against $base"
