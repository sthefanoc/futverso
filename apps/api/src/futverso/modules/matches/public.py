"""Read facade of the matches module for other modules (architecture §3).

Ingestion reconciles source observations against current matches through
``match_snapshots``, ``stage_match_index`` and ``check_observation`` (ADR-023), and the
re-exported state types; it never imports the rules or the repository. Publication
(ADR-024) finds the revisions its records produced with ``revision_versions_by_record``.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog.public import StageContext
from futverso.modules.matches import repository
from futverso.modules.matches.errors import InvalidStatusTransitionError, MatchValidationError
from futverso.modules.matches.models import (
    DatasetRelease,
    Match,
    MatchRevision,
    MatchStatus,
    PointAdjustment,
)
from futverso.modules.matches.rules import (
    MatchState,
    Score,
    check_kickoff,
    check_leg,
    check_score,
    check_transition,
    state_checksum,
)
from futverso.modules.matches.service import INGESTION_SLOT_PREFIX, revision_state

__all__ = [
    "INGESTION_SLOT_PREFIX",
    "AdjustmentFact",
    "InvalidStatusTransitionError",
    "MatchFact",
    "MatchHead",
    "MatchSnapshot",
    "MatchState",
    "MatchStatus",
    "MatchValidationError",
    "Score",
    "SlotOwner",
    "SourcedRevision",
    "StageMatchIndex",
    "adjustment_id_by_slot",
    "check_observation",
    "existing_match_ids",
    "match_heads_by_slot",
    "match_snapshots",
    "release_versions_by_note",
    "revision_versions_by_record",
    "season_data_version",
    "season_match_facts",
    "season_revision_sources",
    "stage_adjustments_as_of",
    "stage_match_index",
    "state_checksum",
]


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


@dataclass(frozen=True, slots=True)
class MatchSnapshot:
    """A match's immutable identity and its current state."""

    id: uuid.UUID
    stage_id: uuid.UUID
    round_id: uuid.UUID | None
    home_participation_id: uuid.UUID
    away_participation_id: uuid.UUID
    leg: int | None
    slot: str | None
    version: int
    state: MatchState


async def match_snapshots(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, MatchSnapshot]:
    """The known matches among ``ids`` with their current revision's state."""
    if not ids:
        return {}
    rows = await session.execute(
        select(Match, MatchRevision)
        .join(MatchRevision, MatchRevision.id == Match.current_revision_id)
        .where(Match.id.in_(set(ids)))
    )
    return {
        match.id: MatchSnapshot(
            id=match.id,
            stage_id=match.stage_id,
            round_id=match.round_id,
            home_participation_id=match.home_participation_id,
            away_participation_id=match.away_participation_id,
            leg=match.leg,
            slot=match.slot,
            version=match.current_version,
            state=revision_state(revision),
        )
        for match, revision in rows
    }


type NaturalKey = tuple[uuid.UUID, uuid.UUID, int | None]


@dataclass(frozen=True, slots=True)
class SlotOwner:
    """The match in a slot: its identity and its current state's checksum."""

    match_id: uuid.UUID
    home_participation_id: uuid.UUID
    away_participation_id: uuid.UUID
    round_id: uuid.UUID | None
    leg: int | None
    checksum: str


@dataclass(frozen=True, slots=True)
class StageMatchIndex:
    slots: dict[str, SlotOwner]
    natural_keys: dict[NaturalKey, list[uuid.UUID]]  # (home, away, leg) -> match ids


async def stage_match_index(session: AsyncSession, stage_id: uuid.UUID) -> StageMatchIndex:
    """The stage's taken slots (with their match) and its matches by (home, away, leg)."""
    rows = await session.execute(
        select(
            Match.id, Match.slot, Match.home_participation_id, Match.away_participation_id,
            Match.leg, Match.round_id, MatchRevision.checksum,
        )
        .join(MatchRevision, MatchRevision.id == Match.current_revision_id)
        .where(Match.stage_id == stage_id)
    )  # fmt: skip
    slots: dict[str, SlotOwner] = {}
    keys: dict[NaturalKey, list[uuid.UUID]] = {}
    for match_id, slot, home, away, leg, round_id, checksum in rows:
        if slot is not None:
            slots[slot] = SlotOwner(match_id, home, away, round_id, leg, checksum)
        keys.setdefault((home, away, leg), []).append(match_id)
    return StageMatchIndex(slots=slots, natural_keys=keys)


async def revision_versions_by_record(
    session: AsyncSession, pairs: Sequence[tuple[uuid.UUID, uuid.UUID]]
) -> dict[tuple[uuid.UUID, uuid.UUID], int]:
    """``(match id, source record id) -> dataset version`` of the first revision of the
    match observed in that record, for the pairs that have one (ADR-024)."""
    if not pairs:
        return {}
    rows = await session.execute(
        select(
            MatchRevision.match_id,
            MatchRevision.source_record_id,
            func.min(MatchRevision.dataset_version),
        )
        .where(tuple_(MatchRevision.match_id, MatchRevision.source_record_id).in_(set(pairs)))
        .group_by(MatchRevision.match_id, MatchRevision.source_record_id)
    )
    return {
        (match_id, record_id): version
        for match_id, record_id, version in rows
        if record_id is not None
    }


def check_observation(
    stage: StageContext,
    leg: int | None,
    previous: MatchState | None,
    new: MatchState,
    observed_at: datetime,
) -> None:
    """The rules ``publish_release`` applies to a non-correction change (ADR-008).

    Raises ``InvalidStatusTransitionError`` for a status or published-result conflict and
    another ``MatchValidationError`` for any other broken rule.
    """
    check_kickoff(new, observed_at)
    check_leg(stage, leg)
    check_score(new, stage, leg)
    check_transition(previous, new, correction=False)


# Coverage (task 03.5a, ADR-026).


@dataclass(frozen=True, slots=True)
class MatchFact:
    """A match of a season as coverage counts it: its identity and current state."""

    id: uuid.UUID
    stage_id: uuid.UUID
    round_id: uuid.UUID | None
    home_participation_id: uuid.UUID
    away_participation_id: uuid.UUID
    leg: int | None
    status: MatchStatus
    counted: bool  # the current revision counts for the standings
    sourced: bool  # the current revision cites a source record
    source_record_id: uuid.UUID | None = None  # the record it cites (takedowns, ADR-030)


async def season_match_facts(session: AsyncSession, season_id: uuid.UUID) -> list[MatchFact]:
    """Every match of the season with its current revision, by id. One query."""
    rows = await session.execute(
        select(
            Match.id, Match.stage_id, Match.round_id, Match.home_participation_id,
            Match.away_participation_id, Match.leg, Match.status, MatchRevision.counted,
            MatchRevision.source_record_id,
        )
        .join(MatchRevision, MatchRevision.id == Match.current_revision_id)
        .where(Match.season_id == season_id)
        .order_by(Match.id)
    )  # fmt: skip
    return [
        MatchFact(
            id_,
            stage,
            round_,
            home,
            away,
            leg,
            MatchStatus(status),
            counted,
            record is not None,
            record,
        )
        for id_, stage, round_, home, away, leg, status, counted, record in rows
    ]


@dataclass(frozen=True, slots=True)
class SourcedRevision:
    """The revisions of one match that cite one source record, aggregated."""

    match_id: uuid.UUID
    source_record_id: uuid.UUID
    counted: bool  # at least one of them counts for the standings
    last_published_at: datetime


async def season_revision_sources(
    session: AsyncSession, season_id: uuid.UUID
) -> list[SourcedRevision]:
    """Per (match, source record) of the season: whether a revision citing the record
    counted, and when the last one was published. One query."""
    rows = await session.execute(
        select(
            MatchRevision.match_id, MatchRevision.source_record_id,
            func.bool_or(MatchRevision.counted), func.max(DatasetRelease.published_at),
        )
        .join(Match, Match.id == MatchRevision.match_id)
        .join(DatasetRelease, DatasetRelease.version == MatchRevision.dataset_version)
        .where(Match.season_id == season_id, MatchRevision.source_record_id.is_not(None))
        .group_by(MatchRevision.match_id, MatchRevision.source_record_id)
        .order_by(MatchRevision.match_id, MatchRevision.source_record_id)
    )  # fmt: skip
    return [
        SourcedRevision(match_id, record_id, counted, published_at)
        for match_id, record_id, counted, published_at in rows
        if record_id is not None
    ]


async def season_data_version(
    session: AsyncSession, season_id: uuid.UUID, stage_ids: Sequence[uuid.UUID]
) -> int:
    """The last dataset version that changed a match or an adjustment of the season
    (0 when none did). One query."""
    revisions = (
        select(func.max(MatchRevision.dataset_version))
        .join(Match, Match.id == MatchRevision.match_id)
        .where(Match.season_id == season_id)
        .scalar_subquery()
    )
    adjustments = (
        select(func.max(PointAdjustment.dataset_version))
        .where(PointAdjustment.stage_id.in_(set(stage_ids)))
        .scalar_subquery()
    )
    version = await session.scalar(select(func.coalesce(func.greatest(revisions, adjustments), 0)))
    return int(version or 0)


# Certification and the coverage API (task 03.5b, ADR-026).


async def lock_publication(session: AsyncSession) -> None:
    """Wait for any release in progress and hold off new ones until the transaction ends."""
    await repository.lock_publication(session)


async def latest_dataset_version(session: AsyncSession) -> int | None:
    """The latest dataset release; ``None`` before the first. One query."""
    return await repository.latest_dataset_version(session)
