"""Ingestion reads for operators: the latest run, scope counts, issues and unmapped keys.

Read-only; the admin CLI's ``ingest report`` (03.3b) prints these. Issues carry
identifiers only (external ids, mapping keys, codes, field names), never source values.
"""

import uuid
from typing import Any

from sqlalchemy import Integer, String, cast, column, func, literal_column, select
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion.contract import IssueCode
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    IssueResolution,
    RecordType,
    StagingReconciliation,
    StagingRecord,
)


async def latest_run(
    session: AsyncSession, source_id: uuid.UUID, scope: str
) -> IngestionRun | None:
    return await session.scalar(
        select(IngestionRun)
        .where(IngestionRun.source_id == source_id, IngestionRun.scope == scope)
        .order_by(IngestionRun.started_at.desc(), IngestionRun.created_at.desc())
        .limit(1)
    )


async def scope_counts(
    session: AsyncSession, source_id: uuid.UUID, scope: str
) -> dict[str, dict[str, int]]:
    """Counts of the latest record of each external id: by state and by verdict."""
    latest = (
        select(StagingRecord.id, StagingRecord.validation_state)
        .join(IngestionRun, IngestionRun.id == StagingRecord.run_id)
        .ext(distinct_on(StagingRecord.external_id))
        .where(
            StagingRecord.source_id == source_id,
            StagingRecord.record_type == RecordType.MATCH,
            IngestionRun.scope == scope,
        )
        .order_by(StagingRecord.external_id, StagingRecord.staged_seq.desc())
        .subquery()
    )
    states = await session.execute(
        select(latest.c.validation_state, func.count()).group_by(latest.c.validation_state)
    )
    outcomes = await session.execute(
        select(StagingReconciliation.outcome, func.count())
        .join(latest, latest.c.id == StagingReconciliation.staging_record_id)
        .group_by(StagingReconciliation.outcome)
    )
    return {
        "staging": {state: count for state, count in states},
        "reconciliation": {outcome: count for outcome, count in outcomes},
    }


def _open_in_scope(source_id: uuid.UUID, scope: str) -> Any:
    return (
        select(IngestionIssue)
        .join(IngestionRun, IngestionRun.id == IngestionIssue.run_id)
        .where(
            IngestionRun.source_id == source_id,
            IngestionRun.scope == scope,
            IngestionIssue.resolution == IssueResolution.OPEN,
        )
    )


async def open_issues_by_code(
    session: AsyncSession, source_id: uuid.UUID, scope: str
) -> dict[str, int]:
    issues = _open_in_scope(source_id, scope).subquery()
    rows = await session.execute(select(issues.c.code, func.count()).group_by(issues.c.code))
    return {row[0]: row[1] for row in rows}


async def open_issues(
    session: AsyncSession,
    source_id: uuid.UUID,
    scope: str,
    *,
    limit: int = 50,
    code: str | None = None,
) -> list[IngestionIssue]:
    query = _open_in_scope(source_id, scope)
    if code is not None:
        query = query.where(IngestionIssue.code == code)
    query = query.order_by(IngestionIssue.created_at, IngestionIssue.id).limit(limit)
    return list((await session.scalars(query)).all())


async def unmapped_keys(
    session: AsyncSession, source_id: uuid.UUID, scope: str
) -> list[dict[str, Any]]:
    """The distinct references open ``UNRESOLVED_REFERENCES`` issues name, with the number
    of records each blocks: what an operator has to map."""
    issues = (
        _open_in_scope(source_id, scope)
        .where(IngestionIssue.code == IssueCode.UNRESOLVED_REFERENCES)
        .subquery()
    )
    ref = (
        func.jsonb_array_elements(issues.c.details["refs"])
        .table_valued(column("value", JSONB))
        .alias("ref")
    )
    entity = cast(ref.c.value["entity"].astext, String)
    key = ref.c.value["key"].astext
    mapping = ref.c.value["mapping"].astext
    rows = await session.execute(
        select(entity, key, mapping, cast(func.count(), Integer))
        .select_from(issues)
        .join(ref, literal_column("true"))
        .group_by(entity, key, mapping)
        .order_by(entity, key)
    )
    return [{"entity": e, "key": k, "mapping": m, "records": n} for e, k, m, n in rows]
