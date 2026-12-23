"""Fixtures for tests that need a real PostgreSQL server or a real Redis server.

PostgreSQL: set ``TEST_DATABASE_URL`` (for example
``postgresql+psycopg://futverso:change-me@localhost:5432/futverso_test``). Without it
these tests are skipped, unless ``FUTVERSO_REQUIRE_DB=1`` is set, in which case they fail.

Redis: set ``TEST_REDIS_URL`` (for example ``redis://127.0.0.1:6379/15``; use a dedicated
database index, the tests only delete the keys they create). Without it the Redis tests
are skipped, unless ``FUTVERSO_REQUIRE_REDIS=1`` is set, in which case they fail.
"""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import URL, make_url

from futverso.core.config import normalize_database_url

API_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = API_ROOT / "alembic.ini"
INTEGRATION_DIR = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if INTEGRATION_DIR in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.integration)


def libpq_conninfo(url: URL) -> str:
    """Render a SQLAlchemy URL as a libpq URL usable by ``psycopg.connect``."""
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def database_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        if os.environ.get("FUTVERSO_REQUIRE_DB") == "1":
            pytest.fail("TEST_DATABASE_URL not set but FUTVERSO_REQUIRE_DB=1")
        pytest.skip("TEST_DATABASE_URL not set")
    return normalize_database_url(raw)


@pytest.fixture(scope="session")
def redis_url() -> str:
    raw = os.environ.get("TEST_REDIS_URL")
    if not raw:
        if os.environ.get("FUTVERSO_REQUIRE_REDIS") == "1":
            pytest.fail("TEST_REDIS_URL not set but FUTVERSO_REQUIRE_REDIS=1")
        pytest.skip("TEST_REDIS_URL not set")
    return raw


@pytest.fixture(scope="session")
def database_conninfo(database_url: str) -> str:
    return libpq_conninfo(make_url(database_url))


@pytest.fixture
def fresh_database_url(database_url: str, database_conninfo: str) -> Iterator[str]:
    """Create an empty, uniquely named database for one test and drop it afterwards."""
    name = f"futverso_it_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_conninfo, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_url(database_url).set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(database_conninfo, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
