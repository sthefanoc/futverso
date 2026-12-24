"""Ingestion triggers, CHECKs and keys, driven through raw SQL (03.1 and 03.3a; ADR-022,
ADR-023).

Guards raise SQLSTATE 23000, CHECKs 23514, unique keys 23505 and foreign keys 23503.
Each statement runs in its own transaction.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion import repository
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    RecordType,
    StagingRecord,
)
from tests.integration.provenance.test_provenance_constraints import (
    CHECK,
    GUARD,
    RECORD,
    SOURCE,
    UNIQUE,
    _fails,  # pyright: ignore[reportPrivateUsage]
    _one,  # pyright: ignore[reportPrivateUsage]
)

FOREIGN_KEY = "23503"
RUN = (
    "INSERT INTO ingestion_run (source_id, scope, created_by, started_at)"
    " VALUES (%s, %s, 'ingestao:teste', '2033-06-01T12:00:00Z') RETURNING id"
)
STAGED = (
    "INSERT INTO staging_record (run_id, source_id, record_type, external_id,"
    " source_record_id, checksum, normalized_payload)"
    " VALUES (%s, %s, 'match', %s, %s, repeat('b', 64), '{}') RETURNING id"
)
ISSUE = (
    "INSERT INTO ingestion_issue (run_id, staging_record_id, code, severity, record_ref)"
    " VALUES (%s, %s, 'INVALID_RECORD', 'error', 'line:2') RETURNING id"
)
FINISH = "status = 'succeeded', ended_at = started_at"


@pytest.fixture
def connection(migrated_conninfo: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_conninfo, autocommit=True) as conn:
        yield conn


def _setup(connection: psycopg.Connection) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    source = _one(connection, SOURCE, f"feed-{uuid.uuid4().hex[:8]}")
    record = _one(connection, RECORD, source, "partida-1", None)
    return source, record, _one(connection, RUN, source, "season:2033")


def test_run_lifecycle_counters_and_checks(connection: psycopg.Connection) -> None:
    source, _, run = _setup(connection)
    update = "UPDATE ingestion_run SET {} WHERE id = %s"
    _fails(connection, UNIQUE, RUN, source, "season:2033")  # one running run per scope
    _one(connection, RUN, source, "season:2034")
    for change in (
        "records_seen = 1",  # the counts must add up
        "status = 'succeeded'",  # a finished run has an end
        "status = 'failed', ended_at = started_at",  # a failed run has a code
        "cursor = 'https://feed.example/p2'",
        "cursor = 'a b'",
        "error_code = 'lower'",
    ):
        _fails(connection, CHECK, update.format(change), run)
    _fails(connection, CHECK, RUN, source, "no scope")
    connection.execute(
        "UPDATE ingestion_run SET records_seen = 2, records_staged = 2, pages_done = 1"
        " WHERE id = %s",
        (run,),
    )
    for change in ("records_seen = 1, records_staged = 1", "pages_done = 0", "scope = 'season:x'"):
        _fails(connection, GUARD, update.format(change), run)
    _fails(connection, GUARD, "DELETE FROM ingestion_run WHERE id = %s", run)
    connection.execute(
        update.format("status = 'failed', error_code = 'X', ended_at = started_at"), (run,)
    )
    _fails(connection, GUARD, update.format("error_code = 'Y'"), run)  # finished: immutable
    _fails(connection, GUARD, update.format("status = 'succeeded'"), run)
    connection.execute(
        update.format("status = 'running', error_code = NULL, ended_at = NULL"), (run,)
    )
    connection.execute(update.format(FINISH), (run,))
    _fails(connection, GUARD, update.format("status = 'running', ended_at = NULL"), run)


def test_staging_keys_state_and_guard(connection: psycopg.Connection) -> None:
    source, record, run = _setup(connection)
    other_source = _one(connection, SOURCE, "feed-outro")
    staged = _one(connection, STAGED, run, source, "partida-1", record)
    _fails(connection, UNIQUE, STAGED, run, source, "partida-1", record)
    _fails(connection, FOREIGN_KEY, STAGED, run, other_source, "partida-2", record)
    other_record = _one(connection, RECORD, other_source, "partida-9", None)
    _fails(connection, FOREIGN_KEY, STAGED, run, source, "partida-3", other_record)
    update = "UPDATE staging_record SET {} WHERE id = %s"
    _fails(connection, CHECK, update.format("validation_state = 'archived'"), staged)
    for change in ("checksum = repeat('c', 64)", "normalized_payload = '{\"a\": 1}'"):
        _fails(connection, GUARD, update.format(change), staged)
    _fails(connection, GUARD, update.format(PUBLISH), staged)  # only a reconciled record
    connection.execute(update.format("validation_state = 'blocked'"), (staged,))
    _fails(connection, GUARD, update.format("validation_state = 'staged'"), staged)
    _fails(connection, GUARD, "DELETE FROM staging_record WHERE id = %s", staged)


PUBLISH = "validation_state = 'published', published_version = 1"


def test_a_published_record_keeps_its_version(connection: psycopg.Connection) -> None:
    """ADR-024: reconciled -> published once, with the release that carries it."""
    source, record, run = _setup(connection)
    connection.execute(
        "INSERT INTO dataset_release (version, cause, created_by) VALUES (1, 'ingestion', 'a:b')"
    )
    staged = _one(connection, STAGED, run, source, "partida-1", record)
    update = "UPDATE staging_record SET {} WHERE id = %s"
    connection.execute(update.format("validation_state = 'reconciled'"), (staged,))
    _fails(connection, CHECK, update.format("validation_state = 'published'"), staged)
    _fails(connection, CHECK, update.format("published_version = 1"), staged)
    missing = "validation_state = 'published', published_version = 999"
    _fails(connection, FOREIGN_KEY, update.format(missing), staged)
    connection.execute(update.format(PUBLISH), (staged,))
    for change in ("validation_state = 'reconciled', published_version = NULL",
                   "published_version = NULL", "validation_state = 'quarantined'"):  # fmt: skip
        _fails(connection, GUARD, update.format(change), staged)


def test_issues_link_within_their_run_and_resolve_once(connection: psycopg.Connection) -> None:
    source, record, run = _setup(connection)
    staged = _one(connection, STAGED, run, source, "partida-1", record)
    other_run = _one(connection, RUN, source, "season:2034")
    _fails(connection, FOREIGN_KEY, ISSUE, other_run, staged)  # another run's record
    issue = _one(connection, ISSUE, run, staged)
    update = "UPDATE ingestion_issue SET {} WHERE id = %s"
    _fails(connection, CHECK, update.format("resolution = 'resolved'"), issue)  # no reviewer
    _fails(connection, GUARD, update.format("code = 'OTHER'"), issue)
    resolve = "resolution = 'ignored', resolved_by = 'admin:teste', resolved_at = now()"
    connection.execute(update.format(resolve), (issue,))
    _fails(connection, GUARD, update.format("resolution_note = 'depois'"), issue)
    _fails(connection, GUARD, "DELETE FROM ingestion_issue WHERE id = %s", issue)


async def test_the_latest_staged_lookup_uses_its_index(session: AsyncSession) -> None:
    statement = (
        select(StagingRecord.id)
        .where(
            StagingRecord.source_id == uuid.UUID(int=1),
            StagingRecord.record_type == RecordType.MATCH,
            StagingRecord.external_id.in_(["partida-1"]),
        )
        .order_by(StagingRecord.external_id, StagingRecord.staged_seq.desc())
        .compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(await session.scalars(text(f"EXPLAIN {statement}")))
    await session.rollback()
    print(f"\n{plan}")  # recorded in the PR
    assert "ix_staging_record_latest" in plan
    assert await repository.latest_staged(session, uuid.UUID(int=1), []) == {}


VERDICT = (
    "INSERT INTO staging_reconciliation (staging_record_id, outcome, reconciled_by,"
    " reconciled_at) VALUES (%s, %s, 'ingestao:teste', now()) RETURNING staging_record_id"
)
OPEN_ISSUE = (
    "INSERT INTO ingestion_issue (run_id, staging_record_id, code, severity, record_ref)"
    " VALUES (%s, %s, %s, 'error', 'partida-1') RETURNING id"
)


def test_reconciliation_states_verdicts_and_open_issues(connection: psycopg.Connection) -> None:
    source, record, run = _setup(connection)
    staged = _one(connection, STAGED, run, source, "partida-1", record)
    update = "UPDATE staging_record SET validation_state = %s WHERE id = %s"
    for state in ("quarantined", "reconciled", "quarantined", "blocked"):
        connection.execute(update, (state, staged))
    for state in ("staged", "reconciled"):
        _fails(connection, GUARD, update, state, staged)  # blocked is final
    other = _one(connection, STAGED, run, source, "partida-2", record)
    connection.execute(update, ("reconciled", other))
    _fails(connection, GUARD, update, "staged", other)

    _one(connection, VERDICT, other, "unresolved")
    _fails(connection, UNIQUE, VERDICT, other, "held")
    _fails(connection, CHECK, VERDICT, staged, "new")  # a new match needs a planned slot
    _fails(connection, CHECK, VERDICT, staged, "unchanged")  # an existing match needs its id
    _fails(connection, CHECK, VERDICT, staged, "lost")
    verdict = "UPDATE staging_reconciliation SET {} WHERE staging_record_id = %s"
    connection.execute(verdict.format("outcome = 'held'"), (other,))
    _fails(connection, GUARD, verdict.format("staging_record_id = %s"), staged, other)
    _fails(
        connection, GUARD, "DELETE FROM staging_reconciliation WHERE staging_record_id = %s", other
    )

    issue = _one(connection, OPEN_ISSUE, run, other, "STATUS_CONFLICT")
    _fails(connection, UNIQUE, OPEN_ISSUE, run, other, "STATUS_CONFLICT")  # one open per code
    _one(connection, OPEN_ISSUE, run, other, "CONFLICTING_DUPLICATE")
    _one(connection, OPEN_ISSUE, run, other, "CONFLICTING_DUPLICATE")  # sync may repeat these
    connection.execute(
        "UPDATE ingestion_issue SET resolution = 'resolved', resolved_by = 'admin:teste',"
        " resolved_at = now() WHERE id = %s",
        (issue,),
    )
    _one(connection, OPEN_ISSUE, run, other, "STATUS_CONFLICT")  # once the first is closed


async def _plan(session: AsyncSession, statement: str) -> str:
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(await session.scalars(text(f"EXPLAIN {statement}")))
    await session.rollback()
    print(f"\n{plan}")  # recorded in the PR
    return plan


async def test_the_reconciliation_lookups_use_indexes(session: AsyncSession) -> None:
    latest = (
        select(StagingRecord.id)
        .join(IngestionRun, IngestionRun.id == StagingRecord.run_id)
        .ext(distinct_on(StagingRecord.external_id))
        .where(
            StagingRecord.source_id == uuid.UUID(int=1),
            StagingRecord.record_type == RecordType.MATCH,
            IngestionRun.scope == "season:2033",
            StagingRecord.external_id > "partida-1",
        )
        .order_by(StagingRecord.external_id, StagingRecord.staged_seq.desc())
        .limit(500)
    )
    assert "ix_staging_record_latest" in await _plan(session, _sql(latest))
    unlinked = select(IngestionIssue.id).where(
        IngestionIssue.code == "CONFLICTING_DUPLICATE",
        IngestionIssue.resolution == "open",
        IngestionIssue.severity == "error",
        IngestionIssue.staging_record_id.is_(None),
        IngestionIssue.record_ref.in_(["partida-1"]),
    )
    # On an empty table the planner may pick either partial index that covers open
    # error issues; both avoid a sequential scan, which is what this guards.
    plan = await _plan(session, _sql(unlinked))
    assert "Seq Scan" not in plan
    assert any(
        name in plan
        for name in ("ix_ingestion_issue_open_unlinked_ref", "ix_ingestion_issue_open_errors")
    )
    linked = select(IngestionIssue.id).where(
        IngestionIssue.staging_record_id.in_([uuid.UUID(int=2)])
    )
    assert "ix_ingestion_issue_staging_record_id" in await _plan(session, _sql(linked))


def _sql(statement: Any) -> str:
    return str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
