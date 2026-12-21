# syntax=docker/dockerfile:1

# Futverso API image. One image serves the API (default CMD) and runs migrations
# (`alembic upgrade head`, used by the one-shot `migrate` Compose service).
# Base images are pinned by tag and index digest; Dependabot proposes updates. The python
# base is written out in both stages (not through an ARG) so Dependabot can update it.

FROM ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c AS uv

# ---------------------------------------------------------------------------------------
# Builder: resolve the locked runtime dependencies into /app/.venv.
# ---------------------------------------------------------------------------------------
FROM python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS builder

COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Optional BuildKit secret `build_ca`: an extra CA bundle for building behind a
# TLS-intercepting proxy (see README). It is mounted only during the RUN step and never
# stored in a layer. Without it, uv uses its default trust roots.

# Layer 1: third-party dependencies only, cached until uv.lock or pyproject.toml change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --locked --no-dev --no-install-project

# Layer 2: the project itself, installed non-editable (no source tree at runtime).
COPY pyproject.toml uv.lock README.md ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --locked --no-dev --no-editable

# ---------------------------------------------------------------------------------------
# Runtime: no uv, no compilers, no dev dependencies; runs as a fixed non-root UID/GID.
# ---------------------------------------------------------------------------------------
FROM python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS runtime

RUN groupadd --system --gid 10001 futverso \
    && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin futverso

# Application files stay owned by root and are not writable by the app user.
COPY --from=builder /app/.venv /app/.venv
COPY alembic.ini /app/alembic.ini
COPY migrations/ /app/migrations/

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Declared late so a new commit does not invalidate the dependency layers.
ARG GIT_COMMIT_SHA=
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}
LABEL org.opencontainers.image.source="https://github.com/sthefanoc/futverso" \
      org.opencontainers.image.revision="${GIT_COMMIT_SHA}"

USER 10001:10001

EXPOSE 8000

# Standard library only (no curl in the image); urlopen raises on non-2xx responses.
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]

CMD ["uvicorn", "futverso.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
