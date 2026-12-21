"""Request-scoped session behaviour and readiness against a real PostgreSQL server."""

import io
import json
import logging
from collections.abc import Iterator
from typing import Annotated

import psycopg
import pytest
from fastapi import APIRouter, Body, FastAPI
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from futverso.api.deps import SessionDep
from futverso.core.config import Settings
from futverso.core.logging import configure_logging
from futverso.main import create_app
from tests.conftest import running_client

PROBE_TABLE = "_session_probe"


@pytest.fixture
def probe_table(database_conninfo: str) -> Iterator[None]:
    with psycopg.connect(database_conninfo, autocommit=True) as connection:
        connection.execute(f"DROP TABLE IF EXISTS {PROBE_TABLE}")
        connection.execute(f"CREATE TABLE {PROBE_TABLE} (id int PRIMARY KEY)")
    yield
    with psycopg.connect(database_conninfo, autocommit=True) as connection:
        connection.execute(f"DROP TABLE IF EXISTS {PROBE_TABLE}")


def _probe_count(database_conninfo: str) -> int:
    with psycopg.connect(database_conninfo) as connection:
        row = connection.execute(f"SELECT count(*) FROM {PROBE_TABLE}").fetchone()  # noqa: S608
    assert row is not None
    return int(row[0])


def _app(database_url: str) -> FastAPI:
    app = create_app(
        Settings(APP_ENV="test", DATABASE_URL=SecretStr(database_url)), configure_logs=False
    )
    router = APIRouter(prefix="/_test")

    @router.post("/insert-and-fail/{item_id}")
    async def insert_and_fail(item_id: int, session: SessionDep) -> None:  # pyright: ignore[reportUnusedFunction]
        await session.execute(text(f"INSERT INTO {PROBE_TABLE} (id) VALUES (:id)"), {"id": item_id})  # noqa: S608
        await session.flush()
        raise RuntimeError("fail after insert")

    @router.post("/insert-and-commit/{item_id}")
    async def insert_and_commit(item_id: int, session: SessionDep) -> dict[str, int]:  # pyright: ignore[reportUnusedFunction]
        await session.execute(text(f"INSERT INTO {PROBE_TABLE} (id) VALUES (:id)"), {"id": item_id})  # noqa: S608
        await session.commit()
        return {"id": item_id}

    @router.post("/db-error")
    async def db_error(value: Annotated[str, Body(embed=True)], session: SessionDep) -> None:  # pyright: ignore[reportUnusedFunction]
        # Division by zero: the server message does not echo the bound value, so anything
        # leaking the sentinel would come from SQLAlchemy's parameter rendering.
        await session.execute(text("SELECT CAST(:value AS text), 1 / 0"), {"value": value})

    app.include_router(router)
    return app


async def test_readiness_ready_with_database(database_url: str) -> None:
    app = _app(database_url)
    async with running_client(app) as client:
        live = await client.get("/health/live")
        ready = await client.get("/health/ready")
    assert live.status_code == 200
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}


@pytest.mark.usefixtures("probe_table")
async def test_error_rolls_back_and_releases_connection(
    database_url: str, database_conninfo: str
) -> None:
    app = _app(database_url)
    async with running_client(app, raise_app_exceptions=False) as client:
        engine: AsyncEngine = app.state.engine
        response = await client.post("/_test/insert-and-fail/1")
        assert response.status_code == 500
        assert response.headers["content-type"] == "application/problem+json"
        assert engine.pool.checkedout() == 0  # pyright: ignore[reportAttributeAccessIssue]
        assert _probe_count(database_conninfo) == 0

        response = await client.post("/_test/insert-and-commit/2")
        assert response.status_code == 200
        assert engine.pool.checkedout() == 0  # pyright: ignore[reportAttributeAccessIssue]
        assert _probe_count(database_conninfo) == 1


@pytest.mark.usefixtures("probe_table")
async def test_session_closed_on_success_and_error(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    original_close = AsyncSession.close
    original_rollback = AsyncSession.rollback

    async def close_spy(self: AsyncSession) -> None:
        events.append("close")
        await original_close(self)

    async def rollback_spy(self: AsyncSession) -> None:
        events.append("rollback")
        await original_rollback(self)

    monkeypatch.setattr(AsyncSession, "close", close_spy)
    monkeypatch.setattr(AsyncSession, "rollback", rollback_spy)

    app = _app(database_url)
    async with running_client(app, raise_app_exceptions=False) as client:
        assert (await client.post("/_test/insert-and-commit/10")).status_code == 200
        assert events == ["close"]
        events.clear()
        assert (await client.post("/_test/insert-and-fail/11")).status_code == 500
        assert events == ["rollback", "close"]


async def test_lifespan_disposes_engine_with_open_connections(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    disposed: list[AsyncEngine] = []
    original = AsyncEngine.dispose

    async def spy(self: AsyncEngine, close: bool = True) -> None:
        disposed.append(self)
        await original(self, close)

    monkeypatch.setattr(AsyncEngine, "dispose", spy)
    app = _app(database_url)
    async with running_client(app) as client:
        assert (await client.get("/health/ready")).status_code == 200
        engine: AsyncEngine = app.state.engine
        assert engine.pool.checkedin() == 1  # pyright: ignore[reportAttributeAccessIssue]
    assert disposed == [engine]
    assert engine.pool.checkedin() == 0  # pyright: ignore[reportAttributeAccessIssue]


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    stream = io.StringIO()
    configure_logging(logging.INFO, stream=stream)
    yield stream
    root.handlers[:] = handlers
    root.setLevel(level)


async def test_sql_parameters_not_logged(database_url: str, log_stream: io.StringIO) -> None:
    sentinel = "sentinel-param-7f3a9c"
    app = _app(database_url)
    async with running_client(app) as client:
        response = await client.post("/_test/db-error", json={"value": sentinel})
    assert response.status_code == 500
    assert sentinel not in response.text
    output = log_stream.getvalue()
    error = next(
        json.loads(line)
        for line in output.splitlines()
        if json.loads(line)["message"] == "unhandled exception"
    )
    assert error["error_type"] == "DataError"
    assert "SQL parameters hidden" in error["exception"]
    assert sentinel not in output
