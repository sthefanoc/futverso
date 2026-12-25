from sqlalchemy import DateTime

import futverso.core.events  # pyright: ignore[reportUnusedImport]
import futverso.core.jobs  # pyright: ignore[reportUnusedImport]
import futverso.modules.catalog.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.coverage.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.ingestion.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.matches.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.provenance.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.db import Base

CATALOG_TABLES = {
    "competition",
    "ruleset",
    "season",
    "club",
    "club_alias",
    # Competition structure (02.2a).
    "venue",
    "participation",
    "stage",
    "stage_membership",
    "round",
}
MATCH_TABLES = {"dataset_release", "match", "match_revision", "point_adjustment"}
PROVENANCE_TABLES = {"source", "source_record", "external_mapping", "source_takedown"}
CORE_TABLES = {"outbox_event", "job_run"}
INGESTION_TABLES = {
    "ingestion_run",
    "staging_record",
    "ingestion_issue",
    "staging_reconciliation",
}
# Append-only tables: no ``updated_at``. A release has ``published_at`` instead of
# ``created_at``, a job (03.6) ``started_at``.
CREATED_COLUMN = {"dataset_release": "published_at", "job_run": "started_at"}
# ``source_record`` only allows purging its payload: it has no ``updated_at`` either, nor
# has ``outbox_event``, whose delivery columns say when it changed. A staged record only
# changes its validation state.
NO_UPDATED_AT_TABLES = {
    "ruleset",
    "dataset_release",
    "match_revision",
    "point_adjustment",
    "source_record",
    "outbox_event",
    "staging_record",
    # Certifications (03.5b): append-only.
    "season_certification",
    "source_coverage",
    # Takedowns (03.8a): append-only.
    "source_takedown",
}
COVERAGE_TABLES = {"season_certification", "source_coverage"}
POSTGRES_MAX_IDENTIFIER = 63


def test_models_register_every_module_table() -> None:
    assert set(Base.metadata.tables) == (
        CATALOG_TABLES
        | MATCH_TABLES
        | PROVENANCE_TABLES
        | CORE_TABLES
        | INGESTION_TABLES
        | COVERAGE_TABLES
    )


def test_constraint_and_index_names_are_unique_and_short() -> None:
    names: list[str] = []
    for table in Base.metadata.tables.values():
        names.extend(str(constraint.name) for constraint in table.constraints)
        names.extend(str(index.name) for index in table.indexes)
    assert all(name and name != "None" for name in names)
    assert len(names) == len(set(names))
    assert max(len(name) for name in names) <= POSTGRES_MAX_IDENTIFIER


def test_every_datetime_column_is_timezone_aware() -> None:
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, DateTime):
                assert column.type.timezone, f"{table.name}.{column.name}"


def test_timestamps_except_on_immutable_tables() -> None:
    for name, table in Base.metadata.tables.items():
        created = CREATED_COLUMN.get(name, "created_at")
        assert created in table.columns, name
        assert ("updated_at" in table.columns) == (name not in NO_UPDATED_AT_TABLES), name


def test_every_violable_constraint_maps_to_a_domain_error() -> None:
    """Unique and foreign-key violations never surface as an unmapped IntegrityError.

    A unique constraint whose first column is the primary key (the targets of composite
    foreign keys) cannot be violated and needs no mapping.
    """
    from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

    from futverso.core.errors import AppError
    from futverso.modules.catalog.service import (
        _CONSTRAINT_ERRORS,  # pyright: ignore[reportPrivateUsage]
    )
    from futverso.modules.coverage.errors import CONSTRAINT_ERRORS as COVERAGE_ERRORS
    from futverso.modules.ingestion.errors import CONSTRAINT_ERRORS as INGESTION_ERRORS
    from futverso.modules.matches.errors import CONSTRAINT_ERRORS as MATCH_CONSTRAINT_ERRORS
    from futverso.modules.provenance.errors import CONSTRAINT_ERRORS as PROVENANCE_ERRORS

    mapped = {
        **_CONSTRAINT_ERRORS,
        **MATCH_CONSTRAINT_ERRORS,
        **PROVENANCE_ERRORS,
        **INGESTION_ERRORS,
        **COVERAGE_ERRORS,
    }

    # Only written by an ``ON CONFLICT (task_id)`` upsert (``jobs.begin_attempt``).
    unmapped: list[str] = []
    mapped["uq_job_run_task_id"] = AppError("unused")
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                if next(iter(constraint.columns)).name == "id":
                    continue
            elif not isinstance(constraint, ForeignKeyConstraint):
                continue
            if str(constraint.name) not in mapped:
                unmapped.append(str(constraint.name))
        # Partial unique indexes (``external_mapping``) are violable too.
        unmapped.extend(
            str(index.name)
            for index in table.indexes
            if index.unique and str(index.name) not in mapped
        )
    assert unmapped == []
