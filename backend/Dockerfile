# syntax=docker/dockerfile:1.7
#
# Backend image for DEVELOPMENT: all dependencies including the test tooling, running the Django dev
# server (the source is bind-mounted by compose.yaml). The same image runs the API, the one-shot `migrate`
# service and the `worker` (compose overrides the command). Production is a different image, built from
# deploy/gcp/Dockerfile (Cloud Run).

ARG PYTHON_VERSION=3.13

# uv is a stage of its own, not a `COPY --from=image:tag`: Dependabot's docker ecosystem reads `FROM` lines
# and does not read the image named in a COPY, so a version written there would never be updated.
# deploy/gcp/Dockerfile names the same version (a test, apps/core/tests/test_tool_pins.py, keeps them equal).
FROM ghcr.io/astral-sh/uv:0.13.17 AS uv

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
