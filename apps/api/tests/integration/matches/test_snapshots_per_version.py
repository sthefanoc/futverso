"""Every dataset version stays reproducible after later releases (ADR-008, ADR-019).

Six releases mix fixtures, results, a deduction, its amendment, a score correction and a
revocation. Each version is captured right after its release; after the last one every
earlier version is read again and must equal its capture, derived points included.
"""

import itertools
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.events import OutboxEvent
from futverso.modules.matches import public, repository
from futverso.modules.matches.models import (
    DatasetRelease,
    Match,
    MatchRevision,
    MatchStatus,
    PointAdjustment,
    ReleaseCause,
)
from futverso.modules.matches.service import AdjustmentAmendment, AdjustmentRevocation
from tests.integration.matches.builders import (
    DECIDED_ON,
    create_match,
    deduction,
    finished,
    make_league,
    publish,
    update,
)

COUNTED = {MatchStatus.FINISHED, MatchStatus.AWARDED}


@dataclass(frozen=True)
class Snapshot:
    revisions: list[tuple[uuid.UUID, int, str, str, int | None, int | None]]
    adjustments: list[public.AdjustmentFact]
    points: dict[uuid.UUID, int]


async def _snapshot(session: AsyncSession, stage_id: uuid.UUID, version: int) -> Snapshot:
    revisions = await repository.stage_revisions_as_of(session, stage_id, version)
    adjustments = await public.stage_adjustments_as_of(session, stage_id, version)
    sides = {
        row.id: (row.home_participation_id, row.away_participation_id)
        for row in await session.scalars(select(Match).where(Match.stage_id == stage_id))
    }
    points: dict[uuid.UUID, int] = {}
    for side in sides.values():
        for participation in side:
            points.setdefault(participation, 0)
    # The test's own small table: 3 for a win, 1 for a draw, then the adjustments.
    for revision in revisions:
        if revision.status not in COUNTED or not revision.counted:
            continue
        home, away = sides[revision.match_id]
        assert revision.home_goals is not None
        assert revision.away_goals is not None
        if revision.home_goals == revision.away_goals:
            points[home] += 1
            points[away] += 1
        else:
            points[home if revision.home_goals > revision.away_goals else away] += 3
    for fact in adjustments:
        points[fact.participation_id] += fact.points
    return Snapshot(
        revisions=[
            (row.match_id, row.version, row.checksum, row.status, row.home_goals, row.away_goals)
            for row in revisions
        ],
        adjustments=adjustments,
        points=points,
    )


async def _counts(session: AsyncSession) -> tuple[int, ...]:
    tables = (DatasetRelease, MatchRevision, PointAdjustment, OutboxEvent)
    return tuple(
        [await session.scalar(select(func.count()).select_from(table)) or 0 for table in tables]
    )


async def test_every_version_is_reproducible(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b, c, d = league.members
    stage = league.stage_id
    captured: dict[int, Snapshot] = {}
    counts: list[tuple[int, ...]] = []

    async def capture(version: int) -> None:
        captured[version] = await _snapshot(session, stage, version)
        counts.append(await _counts(session))

    # v1 and v2: one fixture each.
    ab = await create_match(session, stage, a, b, slot="ab")
    await capture(1)
    cd = await create_match(session, stage, c, d, slot="cd")
    await capture(2)
    # v3: both results.
    await publish(session, update(ab, 1, finished(2, 0)), update(cd, 1, finished(1, 1)))
    await capture(3)
    # v4: a deduction of 3 points for A.
    result = await publish(session, adjustments=(deduction(stage, a, -3),))
    [root] = result.adjustment_ids
    await capture(4)
    # v5: the deduction is amended to 6 points, and C-D is corrected to 0-1.
    await publish(
        session,
        update(cd, 2, finished(0, 1)),
        adjustments=(
            AdjustmentAmendment(
                supersedes_id=root, points=-6, reason="Fictional appeal", effective_on=DECIDED_ON
            ),
        ),
        cause=ReleaseCause.CORRECTION,
    )
    [amended] = (
        await session.scalars(
            select(PointAdjustment.id).where(PointAdjustment.supersedes_id == root)
        )
    ).all()
    await capture(5)
    # v6: the amended deduction is revoked.
    await publish(
        session,
        adjustments=(
            AdjustmentRevocation(
                supersedes_id=amended,
                reason="Fictional decision overturned",
                effective_on=DECIDED_ON,
            ),
        ),
    )
    await capture(6)

    expected_points = {
        1: {a: 0, b: 0},
        2: {a: 0, b: 0, c: 0, d: 0},
        3: {a: 3, b: 0, c: 1, d: 1},
        4: {a: 0, b: 0, c: 1, d: 1},
        5: {a: -3, b: 0, c: 0, d: 3},
        6: {a: 3, b: 0, c: 0, d: 3},
    }
    await session.rollback()
    for version, snapshot in captured.items():
        again = await _snapshot(session, stage, version)
        # Matches published later appear with zero points in the derived table only.
        assert again.revisions == snapshot.revisions, version
        assert again.adjustments == snapshot.adjustments, version
        assert {k: v for k, v in again.points.items() if k in snapshot.points} == snapshot.points
        assert snapshot.points == expected_points[version], version

    assert [len(captured[v].revisions) for v in range(1, 7)] == [1, 2, 2, 2, 2, 2]
    assert [[f.points for f in captured[v].adjustments] for v in range(1, 7)] == [
        [], [], [], [-3], [-6], []
    ]  # fmt: skip
    for earlier, later in itertools.pairwise(counts):  # no row ever disappears
        assert all(e <= n for e, n in zip(earlier, later, strict=True))
    releases, revisions, adjustments, events = counts[-1]
    assert (releases, revisions, adjustments) == (6, 5, 3)
    assert events == releases  # one data.changed event per release
