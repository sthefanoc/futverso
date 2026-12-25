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


BASELINE = "068eed79570d"
CATALOG_CORE = "3f9246a44bb2"
STRUCTURE = "4270b90f978f"
MATCHES = "f9bcbf0100bc"
PROVENANCE = "9f27a55eb1ca"
ADJUSTMENTS = "00ea59b095b0"
CATALOG_TABLES = {"competition", "ruleset", "season", "club", "club_alias"}
STRUCTURE_TABLES = {"venue", "participation", "stage", "stage_membership", "round"}
MATCH_TABLES = {"dataset_release", "match", "match_revision"}
MATCH_TRIGGERS = {
    "trg_dataset_release_immutable",
    "trg_match_revision_immutable",
    "trg_match_guard",
    "trg_match_projection_consistent",
    "trg_match_revision_projection_consistent",
}
MATCH_FUNCTIONS = {"matches_row_immutable", "matches_match_guard", "matches_check_projection"}
PROVENANCE_TABLES = {"source", "source_record", "external_mapping"}
PROVENANCE_TRIGGERS = {"trg_source_guard", "trg_source_record_guard", "trg_external_mapping_guard"}
PROVENANCE_FUNCTIONS = {
    "provenance_source_guard",
    "provenance_source_record_guard",
    "provenance_mapping_guard",
}
ADJUSTMENT_TABLES = {"point_adjustment", "outbox_event"}
ADJUSTMENT_TRIGGERS = {
    "trg_point_adjustment_immutable",
    "trg_point_adjustment_supersedes",
    "trg_outbox_event_guard",
}
ADJUSTMENT_FUNCTIONS = {"matches_check_supersedes", "core_outbox_guard"}
INGESTION = "5c0e3d7a91b4"
INGESTION_TABLES = {"ingestion_run", "staging_record", "ingestion_issue"}
INGESTION_TRIGGERS = {
    "trg_ingestion_run_guard",
    "trg_staging_record_guard",
    "trg_ingestion_issue_guard",
}
INGESTION_FUNCTIONS = {
    "ingestion_run_guard",
    "ingestion_staging_record_guard",
    "ingestion_issue_guard",
}
RECONCILIATION_TABLES = {"staging_reconciliation"}
RECONCILIATION_ROUTINES = (
    {"trg_staging_reconciliation_guard"},
    {"ingestion_reconciliation_guard"},
)
PUBLICATION = "31242df169d0"
COVERAGE_TABLES = {"season_certification", "source_coverage"}
COVERAGE_ROUTINES = (
    {
        "trg_season_certification_immutable",
        "trg_source_coverage_immutable",
        "trg_source_coverage_of_certify",
    },
    {"coverage_row_immutable", "coverage_snapshot_of_certify"},
)
COVERAGE = "fe4cac80754b"
JOB_ROUTINES = ({"trg_job_run_guard"}, {"core_job_run_guard"})
JOB = "17eccb739232"
TAKEDOWN_ROUTINES = ({"trg_source_takedown_guard"}, {"provenance_source_takedown_guard"})


def _insert_job(url: str) -> None:
    engine = create_engine(_sync_url(url))
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO job_run (task_name, task_id, job_key, status, attempts,"
                    " max_attempts, error_code, actor, ended_at) VALUES"
                    " ('futverso.ingestion.sync_scope', 'migration-task', 'ingestion.sync:x',"
                    " 'dead', 1, 1, 'UNKNOWN_SOURCE', 'worker:test', now())"
                )
            )
    finally:
        engine.dispose()


def _columns(url: str, table: str) -> set[str]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            return {str(column["name"]) for column in inspect(connection).get_columns(table)}
    finally:
        engine.dispose()


def _season_unique_constraints(url: str) -> set[str]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            return {
                str(constraint["name"])
                for constraint in inspect(connection).get_unique_constraints("season")
            }
    finally:
        engine.dispose()


def _unique_constraints(url: str, table: str = "source_record") -> set[str]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            return {str(c["name"]) for c in inspect(connection).get_unique_constraints(table)}
    finally:
        engine.dispose()


def _routines(url: str) -> tuple[set[str], set[str]]:
    """Names of user triggers and of the modules' plpgsql functions."""
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            triggers = set(
                connection.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))
            )
            functions = set(
                connection.scalars(
                    text(
                        "SELECT proname FROM pg_proc"
                        " WHERE proname LIKE 'catalog\\_%' OR proname LIKE 'matches\\_%'"
                        " OR proname LIKE 'provenance\\_%' OR proname LIKE 'core\\_%'"
                        " OR proname LIKE 'ingestion\\_%' OR proname LIKE 'coverage\\_%'"
                    )
                )
            )
            return triggers, functions
    finally:
        engine.dispose()


def test_single_head_descends_from_the_baseline() -> None:
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    heads = script.get_heads()
    assert len(heads) == 1
    chain = list(script.walk_revisions(base="base", head=heads[0]))
    assert chain[-1].revision == BASELINE
    assert chain[-1].doc == "baseline"
    assert chain[-1].down_revision is None


def test_upgrade_downgrade_upgrade_round_trip(fresh_database_url: str) -> None:
    config = _alembic_config(fresh_database_url)
    head = ScriptDirectory.from_config(config).get_current_head()

    assert _tables(fresh_database_url) == set()

    command.upgrade(config, "head")
    assert _version_rows(fresh_database_url) == [head]
    assert _tables(fresh_database_url) == {
        "alembic_version",
        *CATALOG_TABLES,
        *STRUCTURE_TABLES,
        *MATCH_TABLES,
        *PROVENANCE_TABLES,
        *ADJUSTMENT_TABLES,
        *INGESTION_TABLES,
        *RECONCILIATION_TABLES,
        *COVERAGE_TABLES,
        "job_run",
        "source_takedown",
    }
    assert "uq_season_id_competition_id" in _season_unique_constraints(fresh_database_url)
    adjustment_routines = (
        {"trg_ruleset_immutable", *MATCH_TRIGGERS, *PROVENANCE_TRIGGERS, *ADJUSTMENT_TRIGGERS},
        {
            "catalog_ruleset_immutable",
            *MATCH_FUNCTIONS,
            *PROVENANCE_FUNCTIONS,
            *ADJUSTMENT_FUNCTIONS,
        },
    )
    ingestion_routines = (
        adjustment_routines[0] | INGESTION_TRIGGERS,
        adjustment_routines[1] | INGESTION_FUNCTIONS,
    )
    reconciliation_routines = (
        ingestion_routines[0] | RECONCILIATION_ROUTINES[0],
        ingestion_routines[1] | RECONCILIATION_ROUTINES[1],
    )
    coverage_routines = (
        reconciliation_routines[0] | COVERAGE_ROUTINES[0],
        reconciliation_routines[1] | COVERAGE_ROUTINES[1],
    )
    job_routines = (coverage_routines[0] | JOB_ROUTINES[0], coverage_routines[1] | JOB_ROUTINES[1])
    assert _routines(fresh_database_url) == (
        job_routines[0] | TAKEDOWN_ROUTINES[0],
        job_routines[1] | TAKEDOWN_ROUTINES[1],
    )
    assert "normalized_payload_purged_at" in _columns(fresh_database_url, "staging_record")
    assert "source_id" in _columns(fresh_database_url, "club_alias")
    assert "source_record_id" in _columns(fresh_database_url, "match_revision")
    assert "uq_source_record_id_source_id" in _unique_constraints(fresh_database_url)

    command.check(config)  # raises if models and schema drift

    command.downgrade(config, JOB)
    assert "source_takedown" not in _tables(fresh_database_url)
    assert "normalized_payload_purged_at" not in _columns(fresh_database_url, "staging_record")
    assert _routines(fresh_database_url) == job_routines

    _insert_job(fresh_database_url)  # the downgrade drops the table with its rows
    command.downgrade(config, COVERAGE)
    assert "job_run" not in _tables(fresh_database_url)
    assert _routines(fresh_database_url) == coverage_routines
    command.upgrade(config, "head")
    _insert_job(fresh_database_url)
    command.downgrade(config, COVERAGE)

    command.downgrade(config, PUBLICATION)
    assert not _tables(fresh_database_url) & COVERAGE_TABLES
    assert _routines(fresh_database_url) == reconciliation_routines

    command.downgrade(config, INGESTION)
    assert not _tables(fresh_database_url) & RECONCILIATION_TABLES
    assert _routines(fresh_database_url) == ingestion_routines

    command.downgrade(config, ADJUSTMENTS)
    assert _version_rows(fresh_database_url) == [ADJUSTMENTS]
    assert not _tables(fresh_database_url) & INGESTION_TABLES
    assert _routines(fresh_database_url) == adjustment_routines
    assert "uq_source_record_id_source_id" not in _unique_constraints(fresh_database_url)

    command.downgrade(config, PROVENANCE)
    assert _version_rows(fresh_database_url) == [PROVENANCE]
    assert _tables(fresh_database_url) == {
        "alembic_version",
        *CATALOG_TABLES,
        *STRUCTURE_TABLES,
        *MATCH_TABLES,
        *PROVENANCE_TABLES,
    }
    assert _routines(fresh_database_url) == (
        {"trg_ruleset_immutable", *MATCH_TRIGGERS, *PROVENANCE_TRIGGERS},
        {"catalog_ruleset_immutable", *MATCH_FUNCTIONS, *PROVENANCE_FUNCTIONS},
    )

    command.downgrade(config, MATCHES)
    assert _version_rows(fresh_database_url) == [MATCHES]
    assert _tables(fresh_database_url) == {
        "alembic_version",
        *CATALOG_TABLES,
        *STRUCTURE_TABLES,
        *MATCH_TABLES,
    }
    assert _routines(fresh_database_url) == (
        {"trg_ruleset_immutable", *MATCH_TRIGGERS},
        {"catalog_ruleset_immutable", *MATCH_FUNCTIONS},
    )
    assert "source_id" not in _columns(fresh_database_url, "club_alias")
    assert "source_record_id" not in _columns(fresh_database_url, "match_revision")

    command.downgrade(config, STRUCTURE)
    assert _version_rows(fresh_database_url) == [STRUCTURE]
    assert _tables(fresh_database_url) == {"alembic_version", *CATALOG_TABLES, *STRUCTURE_TABLES}
    assert _routines(fresh_database_url) == (
        {"trg_ruleset_immutable"},
        {"catalog_ruleset_immutable"},
    )

    command.downgrade(config, CATALOG_CORE)
    assert _version_rows(fresh_database_url) == [CATALOG_CORE]
    assert _tables(fresh_database_url) == {"alembic_version", *CATALOG_TABLES}
    assert "uq_season_id_competition_id" not in _season_unique_constraints(fresh_database_url)

    command.downgrade(config, BASELINE)
    assert _version_rows(fresh_database_url) == [BASELINE]
    assert _tables(fresh_database_url) == {"alembic_version"}
    assert _routines(fresh_database_url) == (set(), set())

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
    assert "CREATE TABLE club (" in output
    assert "CREATE TRIGGER trg_ruleset_immutable" in output
    assert "CREATE TABLE stage_membership (" in output
    assert "CREATE TABLE match_revision (" in output
    assert "CREATE CONSTRAINT TRIGGER trg_match_projection_consistent" in output
    assert "CREATE TABLE source_record (" in output
    assert "CREATE TRIGGER trg_source_record_guard" in output
    assert "CREATE TABLE point_adjustment (" in output
    assert "CREATE TRIGGER trg_outbox_event_guard" in output
    assert "CREATE TABLE staging_record (" in output
    assert "CREATE TRIGGER trg_ingestion_run_guard" in output
