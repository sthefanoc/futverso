"""Read facade of the matches module for other modules (architecture §3)."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.matches import repository
from futverso.modules.matches.models import DatasetRelease, Match, MatchStatus, PointAdjustment


async def existing_match_ids(session: AsyncSession, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among ``ids`` that are matches."""
    if not ids:
        return set()
    return set(await session.scalars(select(Match.id).where(Match.id.in_(set(ids)))))


@dataclass(frozen=True, slots=True)
class AdjustmentFact:
    """A point adjustment in effect at some dataset version (ADR-019)."""

    id: uuid.UUID
    stage_id: uuid.UUID
    participation_id: uuid.UUID
    points: int
    reason: str
    effective_on: date
    effective_round_id: uuid.UUID | None
    dataset_version: int


async def stage_adjustments_as_of(
    session: AsyncSession, stage_id: uuid.UUID, dataset_version: int
) -> list[AdjustmentFact]:
    """The stage's adjustments in effect at ``dataset_version``, by (effective_on, id).

    Amended rows are replaced by their amendment and revoked rows are absent, as far as
    those later rows were published at or before the version.
    """
    rows = await repository.stage_adjustments_as_of(session, stage_id, dataset_version)
    return [
        AdjustmentFact(
            id=row.id,
            stage_id=row.stage_id,
            participation_id=row.participation_id,
            points=row.points,
            reason=row.reason,
            effective_on=row.effective_on,
            effective_round_id=row.effective_round_id,
            dataset_version=row.dataset_version,
        )
        for row in rows
        if row.points is not None  # always set on ``apply`` rows (CHECK)
    ]


@dataclass(frozen=True, slots=True)
class MatchHead:
    """The current version of a match, as ``MatchUpdate.expected_version`` needs it."""

    id: uuid.UUID
    version: int
    status: MatchStatus


async def match_heads_by_slot(session: AsyncSession, stage_id: uuid.UUID) -> dict[str, MatchHead]:
    """``slot -> head`` for the stage's slotted matches."""
    rows = await session.execute(
        select(Match.slot, Match.id, Match.current_version, Match.status).where(
            Match.stage_id == stage_id, Match.slot.is_not(None)
        )
    )
    return {
        slot: MatchHead(id=match_id, version=version, status=MatchStatus(status))
        for slot, match_id, version, status in rows
        if slot is not None
    }


async def release_versions_by_note(session: AsyncSession, notes: Sequence[str]) -> dict[str, int]:
    """``note -> version`` of the releases carrying one of ``notes`` (the first one wins)."""
    if not notes:
        return {}
    rows = await session.execute(
        select(DatasetRelease.note, DatasetRelease.version)
        .where(DatasetRelease.note.in_(set(notes)))
        .order_by(DatasetRelease.version)
    )
    found: dict[str, int] = {}
    for note, version in rows:
        if note is not None:
            found.setdefault(note, version)
    return found


async def adjustment_id_by_slot(
    session: AsyncSession, stage_id: uuid.UUID, slot: str
) -> uuid.UUID | None:
    """The root adjustment published in ``slot`` of the stage."""
    return await session.scalar(
        select(PointAdjustment.id).where(
            PointAdjustment.stage_id == stage_id, PointAdjustment.slot == slot
        )
    )
