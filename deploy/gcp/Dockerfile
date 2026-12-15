# syntax=docker/dockerfile:1.7
#
# The ONE application image for Cloud Run: Django, gunicorn and the built single-page app, so there
# is no proxy and no second container. The web service, the `migrate` job and the `worker` job all
# run this image (the jobs override the command).
#
# The build context is the REPOSITORY ROOT (it needs backend/, frontend/ and this directory):
#
#   docker build -f deploy/gcp/Dockerfile -t logistics-tracker .
#
# The existing backend/Dockerfile and frontend/Dockerfile are unchanged; the Compose stacks still use
# them. The root .dockerignore belongs to this build.
#
# Stages: web (build and precompress the SPA) -> python-base, uv -> venv (Python dependencies) -> runtime
# (what ships).
#
# Runs as uid 10001 and writes nowhere but /tmp, so it works with a read-only root file system.

# Base images are written out as a tag AND a digest, not as an ARG-built tag:
#   - the digest is what is pulled, so a rebuild gets the layers CI tested rather than whatever the tag
#     has moved to since (the tag is there for people to read; Docker ignores it when a digest is given);
#   - Dependabot's docker ecosystem reads literal FROM lines but cannot resolve a tag built from an ARG,
#     so with literals it proposes the digest (and version) bumps as a pull request that CI, including the
#     Cloud Run image job, runs against. The digests are the multi-platform index's, so amd64 and arm64
#     both work.
# To change one by hand: `docker buildx imagetools inspect python:3.13-slim-bookworm` prints the digest.
# uv is a stage of its own (below) for the same reason: Dependabot reads `FROM` lines, not the image named in
# a `COPY --from=`. It is pinned by version, not by digest, and backend/Dockerfile names the same version
# (apps/core/tests/test_tool_pins.py keeps them equal).
# The Python base is one stage (python-base) so that the virtualenv built in `venv` and the interpreter
# that runs it in `runtime` can never be different versions.

# ---- web: the built single-page app -------------------------------------------------------------
FROM node:26-alpine@sha256:86e5f875d14818ce8131f24a3e8936c20694140045b8f03b645e60534852424e AS web-deps
WORKDIR /web
COPY frontend/package.json frontend/yarn.lock ./
RUN --mount=type=cache,target=/usr/local/share/.cache/yarn \
    yarn install --frozen-lockfile --network-timeout 100000

FROM web-deps AS web
COPY frontend/ ./
# Type-checks, then bundles into /web/dist.
RUN yarn build
# Brotli and gzip copies beside each compressible file, found and negotiated by Django at request
# time (backend/apps/core/spa.py), so nothing is compressed while a request waits.
COPY deploy/gcp/precompress.mjs /tmp/precompress.mjs
RUN node /tmp/precompress.mjs dist

# ---- python-base: the one Python that builds and runs the application --------------------------
FROM python:3.15-slim-bookworm@sha256:703fe652e2a2e47adbeaad9e7513221004a80f013c7c2e01a5ddccf2854c43cc AS python-base

# ---- uv: the package manager, copied into venv (not into the image that ships) ------------------
FROM ghcr.io/astral-sh/uv:0.13.15 AS uv

# ---- venv: the production Python environment ----------------------------------------------------
FROM python-base AS venv
ENV PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /uv /uvx /bin/
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ---- runtime ------------------------------------------------------------------------------------
FROM python-base AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    HOME=/tmp
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /tmp --no-create-home \
       --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=venv /opt/venv /opt/venv
# Owned by root and not writable by the app user: if MEDIA_BACKEND were left on `filesystem` by
# mistake, an upload would fail loudly ("Permission denied") instead of silently filling an
# in-memory directory that Cloud Run throws away.
COPY backend/ ./
COPY deploy/gcp/gunicorn.conf.py /app/gunicorn.conf.py
# Collect static files and compile the source at build time, so nothing is written at run time.
# The values here exist only to satisfy settings parsing (SPA_DIST_DIR is not set yet, on purpose).
RUN SECRET_KEY=build-only DATABASE_URL=sqlite:////tmp/build.db \
    python manage.py collectstatic --noinput \
    && rm -f /tmp/build.db \
    && python -m compileall -q -j 0 /app \
    && chmod -R go-w,a+rX /app
COPY --from=web /web/dist /app/spa
# Cloud Run sets PORT (8080 unless told otherwise); the value here makes a local `docker run` behave
# the same. SPA_DIST_DIR turns on serving the SPA from Django.
ENV PORT=8080 \
    SPA_DIST_DIR=/app/spa
USER app
EXPOSE 8080
# Cloud Run ignores HEALTHCHECK and uses its own probes (on /api/health: its front end reserves some
# paths ending in "z"); this is for `docker run` and Compose. The one-shot jobs (migrate, worker)
# serve no HTTP: start them with --no-healthcheck.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8080'), timeout=4)"]
CMD ["gunicorn", "--config", "/app/gunicorn.conf.py", "config.wsgi:application"]
