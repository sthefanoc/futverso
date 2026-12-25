"""Shared test fixtures. Unit and API tests never need a running database."""

import logging
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from futverso.core.config import Settings, get_settings

# Port 1 on loopback is never listening: connections fail fast with "connection refused".
UNREACHABLE_DATABASE_URL = "postgresql+psycopg://futverso:s3cr3t-pa55@127.0.0.1:1/futverso"
UNREACHABLE_DB_PASSWORD = "s3cr3t-pa55"  # noqa: S105 - fake credential used to prove redaction

_ENV_VARS = (
    "APP_ENV",
    "DATABASE_URL",
    "MIGRATION_DATABASE_URL",
    "REDIS_URL",
    "LOG_LEVEL",
    "ALLOWED_ORIGINS",
    "WEB_BASE_URL",
    "API_DOCS_ENABLED",
    "READINESS_TIMEOUT_SECONDS",
    "GIT_COMMIT_SHA",
    "WORKER_HEARTBEAT_SECONDS",
    "INGEST_FILES_DIR",
    "INGEST_SCHEDULE_ENABLED",
    "INGEST_SYNC_SCOPES",
    "INGEST_SYNC_INTERVAL_SECONDS",
    "INGEST_SYNC_MAX_RETRIES",
    "INGEST_HTTP_BASE_URL",
    "INGEST_HTTP_ALLOWED_HOSTS",
    "INGEST_HTTP_API_KEY",
    "INGEST_HTTP_API_KEY_HEADER",
    "INGEST_HTTP_TIMEOUT_SECONDS",
    "INGEST_HTTP_MAX_ATTEMPTS",
    "INGEST_HTTP_MAX_RETRY_WAIT_SECONDS",
    "INGEST_HTTP_MIN_INTERVAL_SECONDS",
    "INGEST_HTTP_MAX_REQUESTS",
    "INGEST_HTTP_MAX_RESPONSE_BYTES",
    "FICTIONAL_FEED_API_KEY",
)


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Remove settings variables from the environment and reset the settings cache."""
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


SettingsFactory = Callable[..., Settings]


@pytest.fixture
def make_settings() -> SettingsFactory:
    """Build explicit settings for tests (defaults to an unreachable database)."""

    def factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "APP_ENV": "test",
            "DATABASE_URL": SecretStr(UNREACHABLE_DATABASE_URL),
            "READINESS_TIMEOUT_SECONDS": 1.0,
        }
        values.update(overrides)
        return Settings(**values)

    return factory


@asynccontextmanager
async def running_client(
    app: FastAPI, *, raise_app_exceptions: bool = True
) -> AsyncGenerator[AsyncClient]:
    """Run the app lifespan and yield an HTTPX client bound to it.

    ``ASGITransport`` does not run the lifespan itself, so it is entered explicitly.
    """
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


@pytest.fixture
def restore_root_logger() -> Iterator[None]:
    """Restore root logger handlers and level changed by configure_logging()."""
    root = logging.getLogger()
    access = logging.getLogger("uvicorn.access")
    trace = logging.getLogger("celery.app.trace")
    handlers, level, access_propagate = list(root.handlers), root.level, access.propagate
    trace_level = trace.level
    quiet = {name: logging.getLogger(name).level for name in ("httpx", "httpcore")}
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    access.propagate = access_propagate
    trace.setLevel(trace_level)
    for name, quiet_level in quiet.items():
        logging.getLogger(name).setLevel(quiet_level)
