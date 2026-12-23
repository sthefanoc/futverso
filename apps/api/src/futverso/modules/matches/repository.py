"""Match persistence. Flushes, never commits: the service owns the transaction."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.matches.models import DatasetRelease, Match, MatchRevision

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
