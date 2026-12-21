import asyncio
import io
import json
import logging
import time
from collections.abc import Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from futverso.api import health
from futverso.main import create_app
from tests.conftest import UNREACHABLE_DB_PASSWORD, SettingsFactory, running_client


async def test_liveness_ok_while_database_unreachable(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        live = await client.get("/health/live")
        ready = await client.get("/health/ready")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert live.headers["content-type"] == "application/json"
    assert ready.status_code == 503
    assert ready.json() == {"status": "not_ready"}
    assert ready.headers["content-type"] == "application/json"
    assert ready.headers["cache-control"] == "no-store"
    assert "x-request-id" in ready.headers


async def test_liveness_never_touches_database(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explode(engine: AsyncEngine) -> None:
        raise AssertionError("liveness must not check the database")

    monkeypatch.setattr(health, "check_database", explode)
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get("/health/live")
    assert response.status_code == 200


async def test_readiness_ok_when_check_succeeds(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def succeed(engine: AsyncEngine) -> None:
        return None

    monkeypatch.setattr(health, "check_database", succeed)
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert response.headers["cache-control"] == "no-store"


async def test_readiness_times_out(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(engine: AsyncEngine) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(health, "check_database", hang)
    app = create_app(make_settings(READINESS_TIMEOUT_SECONDS=0.2), configure_logs=False)
    async with running_client(app) as client:
        started = time.perf_counter()
        response = await client.get("/health/ready")
        elapsed = time.perf_counter() - started
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert elapsed < 1.0


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    stream = io.StringIO()
    yield stream
    root.handlers[:] = handlers
    root.setLevel(level)


async def test_readiness_failure_logs_without_secrets(
    make_settings: SettingsFactory, log_stream: io.StringIO
) -> None:
    from futverso.core.logging import configure_logging

    app = create_app(make_settings(), configure_logs=False)
    configure_logging(logging.INFO, stream=log_stream)
    async with running_client(app) as client:
        response = await client.get("/health/ready", headers={"X-Request-ID": "ready-probe-1"})
    assert response.status_code == 503
    output = log_stream.getvalue()
    assert UNREACHABLE_DB_PASSWORD not in output
    assert "127.0.0.1:1" not in output
    records = [json.loads(line) for line in output.splitlines()]
    warning = next(r for r in records if r["message"] == "readiness check failed")
    assert warning["level"] == "WARNING"
    assert warning["request_id"] == "ready-probe-1"
    assert warning["error_type"] == "OperationalError"
    access = next(r for r in records if r["logger"] == "futverso.access")
    assert access["request_id"] == "ready-probe-1"
    assert access["status_code"] == 503
    assert access["path"] == "/health/ready"
    assert access["method"] == "GET"
    assert isinstance(access["duration_ms"], float)


async def test_readiness_times_out_on_hanging_server(make_settings: SettingsFactory) -> None:
    """A server that accepts TCP connections but never answers must not hang readiness."""
    connections: list[asyncio.StreamWriter] = []

    async def accept_and_hang(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connections.append(writer)

    server = await asyncio.start_server(accept_and_hang, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    url = f"postgresql+psycopg://futverso:{UNREACHABLE_DB_PASSWORD}@127.0.0.1:{port}/futverso"
    app = create_app(
        make_settings(DATABASE_URL=url, READINESS_TIMEOUT_SECONDS=0.5), configure_logs=False
    )
    try:
        async with running_client(app) as client:
            started = time.perf_counter()
            response = await client.get("/health/ready")
            elapsed = time.perf_counter() - started
            engine: AsyncEngine = app.state.engine
            assert engine.pool.checkedout() == 0  # pyright: ignore[reportAttributeAccessIssue]
    finally:
        for writer in connections:
            writer.close()
        server.close()
        await server.wait_closed()
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert 0.4 < elapsed < 2.0
    assert connections, "the probe should have reached the fake server"


async def test_probes_support_head(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        live = await client.head("/health/live")
        not_ready = await client.head("/health/ready")

        async def succeed(engine: AsyncEngine) -> None:
            return None

        monkeypatch.setattr(health, "check_database", succeed)
        ready = await client.head("/health/ready")
    assert live.status_code == 200
    assert live.headers["cache-control"] == "no-store"
    assert "x-request-id" in live.headers
    assert not_ready.status_code == 503
    assert not_ready.headers["cache-control"] == "no-store"
    assert ready.status_code == 200
