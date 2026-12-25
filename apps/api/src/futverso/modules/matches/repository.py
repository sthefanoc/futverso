"""Match persistence. Flushes, never commits: the service owns the transaction."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import (
    ColumnElement,
    Integer,
    Row,
    Select,
    Uuid,
    and_,
    column,
    exists,
    func,
    or_,
    select,
    text,
    tuple_,
    values,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from futverso.modules.matches.models import (
    AdjustmentAction,
    DatasetRelease,
    Match,
    MatchRevision,
    PointAdjustment,
)

# hashtextextended('futverso.dataset_release', 0), computed once. Every publication takes
# this transaction-level advisory lock, so release versions are gapless and commit in
# version order (ADR-008).
PUBLICATION_LOCK_KEY = -8040393932721042378


async def lock_publication(session: AsyncSession) -> None:
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": PUBLICATION_LOCK_KEY})


async def next_release_version(session: AsyncSession) -> int:
    """``max(version) + 1``; only correct under the publication lock."""
    latest = await session.scalar(select(func.max(DatasetRelease.version)))
    return (latest or 0) + 1


async def lock_matches(session: AsyncSession, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Match]:
    """The matches, locked ``FOR UPDATE`` in id order (no deadlock between publishers)."""
    if not ids:
        return {}
    rows = await session.scalars(
        select(Match).where(Match.id.in_(ids)).order_by(Match.id).with_for_update()
    )
    return {row.id: row for row in rows}


async def get_match_by_slot(session: AsyncSession, stage_id: uuid.UUID, slot: str) -> Match | None:
    return await session.scalar(
        select(Match).where(Match.stage_id == stage_id, Match.slot == slot).with_for_update()
    )


async def get_revisions(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, MatchRevision]:
    if not ids:
        return {}
    rows = await session.scalars(select(MatchRevision).where(MatchRevision.id.in_(ids)))
    return {row.id: row for row in rows}


async def stage_revisions_as_of(
    session: AsyncSession, stage_id: uuid.UUID, dataset_version: int
) -> Sequence[MatchRevision]:
    """For each match of the stage, its latest revision published at or before the version.

    Matches first published after ``dataset_version`` are absent. Uses the unique
    ``(match_id, dataset_version)`` index, scanned backwards.
    """
    result = await session.scalars(
        select(MatchRevision)
        .join(Match, Match.id == MatchRevision.match_id)
        .where(Match.stage_id == stage_id, MatchRevision.dataset_version <= dataset_version)
        .ext(distinct_on(MatchRevision.match_id))
        .order_by(MatchRevision.match_id, MatchRevision.dataset_version.desc())
    )
    return result.all()


async def lock_adjustments(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, PointAdjustment]:
    """The adjustments to supersede, locked ``FOR UPDATE`` in id order (after the sources)."""
    if not ids:
        return {}
    rows = await session.scalars(
        select(PointAdjustment)
        .where(PointAdjustment.id.in_(ids))
        .order_by(PointAdjustment.id)
        .with_for_update()
    )
    return {row.id: row for row in rows}


async def superseded_ids(session: AsyncSession, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among ``ids`` that a later row already supersedes."""
    if not ids:
        return set()
    rows = await session.scalars(
        select(PointAdjustment.supersedes_id).where(PointAdjustment.supersedes_id.in_(ids))
    )
    return {row for row in rows if row is not None}


async def get_adjustment_by_slot(
    session: AsyncSession, stage_id: uuid.UUID, slot: str
) -> PointAdjustment | None:
    return await session.scalar(
        select(PointAdjustment).where(
            PointAdjustment.stage_id == stage_id, PointAdjustment.slot == slot
        )
    )


async def stage_adjustments_as_of(
    session: AsyncSession, stage_id: uuid.UUID, dataset_version: int
) -> Sequence[PointAdjustment]:
    """The ``apply`` rows of the stage in effect at ``dataset_version``, by (effective_on, id).

    In effect: published at or before the version and not superseded (amended or
    revoked) by a row published at or before it.
    """
    later = aliased(PointAdjustment)
    result = await session.scalars(
        select(PointAdjustment)
        .where(
            PointAdjustment.stage_id == stage_id,
            PointAdjustment.action == AdjustmentAction.APPLY,
            PointAdjustment.dataset_version <= dataset_version,
            ~exists().where(
                later.supersedes_id == PointAdjustment.id,
                later.dataset_version <= dataset_version,
            ),
        )
        .order_by(PointAdjustment.effective_on, PointAdjustment.id)
    )
    return result.all()


@dataclass(frozen=True, slots=True)
class MatchFilters:
    """Enumerated ``GET /matches`` filters (``participation_ids`` resolves ``club_id``)."""

    season_id: uuid.UUID | None = None
    stage_id: uuid.UUID | None = None
    round_id: uuid.UUID | None = None
    participation_ids: Sequence[uuid.UUID] | None = None
    status: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    # Rows matching it are left out (with ``status``: withheld results, ADR-030).
    hidden: ColumnElement[bool] | None = None


type MatchRow = Row[Match, MatchRevision, datetime]


def _current() -> Select[Match, MatchRevision, datetime]:
    """Matches joined to their current revision and its release's ``published_at``."""
    return (
        select(Match, MatchRevision, DatasetRelease.published_at)
        .join(MatchRevision, MatchRevision.id == Match.current_revision_id)
        .join(DatasetRelease, DatasetRelease.version == MatchRevision.dataset_version)
    )


async def latest_dataset_version(session: AsyncSession) -> int | None:
    return await session.scalar(select(func.max(DatasetRelease.version)))


async def list_matches(
    session: AsyncSession,
    filters: MatchFilters,
    *,
    after: tuple[date, datetime, uuid.UUID] | None,
    fetch: int,
) -> Sequence[MatchRow]:
    """Current matches by ``(sort_on, sort_at, id)``: one keyset query, no per-row reads.

    ``sort_on``/``sort_at`` are the generated, null-safe sort columns: unknown dates sort
    last and date-only kickoffs after the timed kickoffs of the same day.
    """
    query = _current()
    if filters.season_id is not None:
        query = query.where(Match.season_id == filters.season_id)
    if filters.stage_id is not None:
        query = query.where(Match.stage_id == filters.stage_id)
    if filters.round_id is not None:
        query = query.where(Match.round_id == filters.round_id)
    if filters.participation_ids is not None:
        ids = list(filters.participation_ids)
        query = query.where(
            or_(Match.home_participation_id.in_(ids), Match.away_participation_id.in_(ids))
        )
    if filters.status is not None:
        query = query.where(Match.status == filters.status)
    if filters.hidden is not None:
        query = query.where(~filters.hidden)
    if filters.date_from is not None or filters.date_to is not None:
        # Range on ``sort_on`` (equal to ``local_date`` when it is known) so the
        # ``(sort_on, sort_at, id)`` indexes serve it; undated matches never match a range,
        # even one that reaches the 9999-12-31 sentinel.
        query = query.where(Match.local_date.is_not(None))
    if filters.date_from is not None:
        query = query.where(Match.sort_on >= filters.date_from)
    if filters.date_to is not None:
        query = query.where(Match.sort_on <= filters.date_to)
    if after is not None:
        query = query.where(tuple_(Match.sort_on, Match.sort_at, Match.id) > after)
    rows = await session.execute(
        query.order_by(Match.sort_on, Match.sort_at, Match.id).limit(fetch)
    )
    return rows.all()


async def get_current_match(session: AsyncSession, match_id: uuid.UUID) -> MatchRow | None:
    rows = await session.execute(_current().where(Match.id == match_id))
    return rows.first()


async def revision_record_links(
    session: AsyncSession, bounds: Sequence[tuple[uuid.UUID, int]]
) -> Sequence[tuple[uuid.UUID, uuid.UUID, int]]:
    """``(match_id, source_record_id, latest version)`` for the revisions of each match up
    to its bound (``(match_id, max version)``) that link a source record. One query.

    The bound keeps the references of a match no newer than the revision shown with it.
    """
    if not bounds:
        return []
    bound = values(column("match_id", Uuid()), column("max_version", Integer()), name="bound").data(
        list(bounds)
    )
    rows = await session.execute(
        select(
            MatchRevision.match_id,
            MatchRevision.source_record_id,
            func.max(MatchRevision.version),
        )
        .join(
            bound,
            and_(
                bound.c.match_id == MatchRevision.match_id,
                MatchRevision.version <= bound.c.max_version,
            ),
        )
        .where(MatchRevision.source_record_id.is_not(None))
        .group_by(MatchRevision.match_id, MatchRevision.source_record_id)
    )
    return [(match_id, record_id, version) for match_id, record_id, version in rows if record_id]
