"""Read facade of ingestion for the coverage module (task 03.5a, ADR-026).

Coverage is the only module that reads ingestion, and only through this facade: which
source scopes feed a season (through confirmed season mappings) and how healthy they
are. Counts only: no issue details, no source values.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion.errors import IngestionValidationError
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    IssueResolution,
    IssueSeverity,
    RecordType,
    StagingRecord,
    ValidationState,
)
from futverso.modules.ingestion.reconciliation import unscope_key
from futverso.modules.ingestion.service import season_scope
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance.public import MappingEntity

__all__ = ["ScopeHealth", "linked_scopes", "scope_health", "seasons_for_scope"]

type Scope = tuple[uuid.UUID, str]  # (source id, scope)


def _season_ref(mapping_key: str) -> str | None:
    """The season reference of a season mapping key (``competition/season``)."""
    parts = unscope_key(mapping_key)
    return parts[1] if len(parts) == 2 else None


async def linked_scopes(session: AsyncSession, season_id: uuid.UUID) -> list[Scope]:
    """The ``(source, season:<ref>)`` scopes whose confirmed season mapping points at the
    season, by source id then scope. One query."""
    scopes: set[Scope] = set()
    for mapping in await provenance.confirmed_mappings(
        session, MappingEntity.SEASON, canonical_id=season_id
    ):
        ref = _season_ref(mapping.external_id)
        try:
            scopes.add((mapping.source_id, season_scope(ref or "")))
        except IngestionValidationError:
            continue  # a key ingestion never wrote: no scope can hold its records
    return sorted(scopes, key=lambda scope: (str(scope[0]), scope[1]))


async def seasons_for_scope(
    session: AsyncSession, source_id: uuid.UUID, season_ref: str
) -> list[uuid.UUID]:
    """The seasons the source's confirmed season mappings for ``season_ref`` point at, by
    id. One query."""
    mappings = await provenance.confirmed_mappings(
        session, MappingEntity.SEASON, source_id=source_id
    )
    found = {m.canonical_id for m in mappings if _season_ref(m.external_id) == season_ref}
    return sorted(found, key=str)


@dataclass(frozen=True, slots=True)
class ScopeHealth:
    open_errors: int = 0
    open_warnings: int = 0
    quarantined: int = 0  # latest record of an external id reconciled with a problem
    unpublished: int = 0  # latest record of an external id staged or reconciled, not published


async def scope_health(session: AsyncSession, scopes: Sequence[Scope]) -> ScopeHealth:
    """Open issues and the latest record states of ``scopes``. Two queries (none when
    there is no scope)."""
    if not scopes:
        return ScopeHealth()
    in_scopes = tuple_(IngestionRun.source_id, IngestionRun.scope).in_(set(scopes))
    issues: dict[str, int] = {
        severity: count
        for severity, count in await session.execute(
            select(IngestionIssue.severity, func.count())
            .join(IngestionRun, IngestionRun.id == IngestionIssue.run_id)
            .where(in_scopes, IngestionIssue.resolution == IssueResolution.OPEN)
            .group_by(IngestionIssue.severity)
        )
    }
    latest = (
        select(StagingRecord.validation_state)
        .join(IngestionRun, IngestionRun.id == StagingRecord.run_id)
        .ext(distinct_on(StagingRecord.source_id, IngestionRun.scope, StagingRecord.external_id))
        .where(in_scopes, StagingRecord.record_type == RecordType.MATCH)
        .order_by(
            StagingRecord.source_id,
            IngestionRun.scope,
            StagingRecord.external_id,
            StagingRecord.staged_seq.desc(),
        )
        .subquery()
    )
    states: dict[str, int] = {
        state: count
        for state, count in await session.execute(
            select(latest.c.validation_state, func.count()).group_by(latest.c.validation_state)
        )
    }
    return ScopeHealth(
        open_errors=issues.get(IssueSeverity.ERROR, 0),
        open_warnings=issues.get(IssueSeverity.WARNING, 0),
        quarantined=states.get(ValidationState.QUARANTINED, 0),
        unpublished=states.get(ValidationState.STAGED, 0)
        + states.get(ValidationState.RECONCILED, 0),
    )
