"""Alembic round trip on a fresh database.

These tests are synchronous on purpose: ``migrations/env.py`` drives the async engine
with ``asyncio.run``, which cannot be nested inside a running event loop.
"""

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from tests.integration.conftest import ALEMBIC_INI


def _alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    config.attributes["configure_logger"] = False
    return config


def _sync_url(url: str) -> str:
    # psycopg 3 provides both sync and async; the sync engine is only used for assertions.
    return make_url(url).render_as_string(hide_password=False)


def _version_rows(url: str) -> list[str]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            if not inspect(connection).has_table("alembic_version"):
                return []
            return list(connection.scalars(text("SELECT version_num FROM alembic_version")))
    finally:
        engine.dispose()


def _tables(url: str) -> set[str]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            return set(inspect(connection).get_table_names())
    finally:
        engine.dispose()


def test_single_baseline_head() -> None:
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    heads = script.get_heads()
    assert len(heads) == 1
    baseline = script.get_revision(heads[0])
    assert baseline is not None
    assert baseline.doc == "baseline"
    assert baseline.down_revision is None


def test_upgrade_downgrade_upgrade_round_trip(fresh_database_url: str) -> None:
    config = _alembic_config(fresh_database_url)
    head = ScriptDirectory.from_config(config).get_current_head()

    assert _tables(fresh_database_url) == set()

    command.upgrade(config, "head")
    assert _version_rows(fresh_database_url) == [head]
    assert _tables(fresh_database_url) == {"alembic_version"}

    command.check(config)  # raises if models and schema drift

    command.downgrade(config, "base")
    assert _version_rows(fresh_database_url) == []

    command.upgrade(config, "head")
    assert _version_rows(fresh_database_url) == [head]


def test_env_reads_url_from_environment(
    fresh_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://invalid:invalid@127.0.0.1:1/invalid")
    monkeypatch.setenv(
        "MIGRATION_DATABASE_URL", fresh_database_url.replace("postgresql+psycopg", "postgresql")
    )
    config = Config(str(ALEMBIC_INI))
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    assert len(_version_rows(fresh_database_url)) == 1


def test_env_requires_a_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    config = Config(str(ALEMBIC_INI))
    config.attributes["configure_logger"] = False
    with pytest.raises(RuntimeError, match="MIGRATION_DATABASE_URL or DATABASE_URL"):
        command.upgrade(config, "head")


def test_offline_sql_generation(capsys: pytest.CaptureFixture[str]) -> None:
    config = _alembic_config("postgresql://u:p@127.0.0.1:1/x")
    command.upgrade(config, "head", sql=True)
    output = capsys.readouterr().out
    assert "CREATE TABLE alembic_version" in output
