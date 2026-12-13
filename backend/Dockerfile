# syntax=docker/dockerfile:1.7
#
# Backend image. Build targets:
#   dev   all dependencies incl. test tooling, runs the Django dev server (source is bind-mounted)
#   prod  slim runtime, non-root, gunicorn, static files collected (the default target)
#
# The same image runs the API (default CMD), the one-shot `migrate` job and the `worker`
# (compose overrides the command).

ARG PYTHON_VERSION=3.13

# uv is a stage of its own, not a `COPY --from=image:tag`: Dependabot's docker ecosystem reads `FROM` lines
# and does not read the image named in a COPY, so a version written there would never be updated.
# deploy/gcp/Dockerfile names the same version (a test, apps/core/tests/test_tool_pins.py, keeps them equal).
FROM ghcr.io/astral-sh/uv:0.13.14 AS uv

FROM python:${PYTHON_VERSION}-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:${PATH}"
COPY --from=uv /uv /uvx /bin/
WORKDIR /app

# ---- dev --------------------------------------------------------------------------------------
FROM base AS dev
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project
COPY . .
EXPOSE 8000
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]

# ---- build (production virtualenv only) -------------------------------------------------------
FROM base AS build
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ---- prod -------------------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim-bookworm AS prod
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --chown=app:app . .
# Collect static files at build time; the values here exist only to satisfy settings parsing.
RUN SECRET_KEY=build-only DATABASE_URL=sqlite:////tmp/build.db \
    python manage.py collectstatic --noinput \
    && rm -f /tmp/build.db
# Equipment photos (MEDIA_BACKEND=filesystem) live on a volume mounted here. Docker gives a fresh
# named volume the ownership of the image's directory at the mount point, so creating it owned by
# the app user is what makes the volume writable by uid 10001. A volume that already exists, or a
# host directory bind-mounted instead, keeps its own ownership and must be chowned to 10001.
RUN mkdir -p /data/media && chown app:app /data/media
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
# The access log is gunicorn's default line with one change: the request is the method, the path and
# the protocol (`%(m)s %(U)s %(H)s`), not `%(r)s`, which includes the query string. A client that sends
# its access key as `?token=...` by mistake would otherwise leave the key in the log.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", \
     "--access-logfile", "-", "--forwarded-allow-ips", "*", \
     "--access-logformat", "%(h)s %(l)s %(u)s %(t)s \"%(m)s %(U)s %(H)s\" %(s)s %(b)s \"%(f)s\" \"%(a)s\""]
