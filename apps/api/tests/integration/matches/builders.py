"""Fictional match builders shared by the match tests (02.3a)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import service as catalog_service
from futverso.modules.catalog.models import Round, Season, Stage, StageMembership, StageType
from futverso.modules.matches.models import MatchStatus, ReleaseCause, TimePrecision
from futverso.modules.matches.rules import MatchState, Score
from futverso.modules.matches.service import (
    AdjustmentChange,
    MatchUpdate,
    NewAdjustment,
    NewMatch,
    PublishResult,
    publish_release,
)
from tests.fixtures.catalog import league_config
from tests.integration.catalog.structure_builders import make_cup, make_participations, make_season

KICKOFF = datetime(2031, 8, 8, 23, 30, tzinfo=UTC)  # 20:30 at UTC-3, local date 2031-08-08
OBSERVED = datetime(2031, 8, 9, 2, 0, tzinfo=UTC)
CREATED_BY = "test:matches"
POSTPONED = MatchState(status=MatchStatus.POSTPONED, time_precision=TimePrecision.UNKNOWN)


@dataclass(frozen=True, slots=True)
class Cup:
    season: Season
    stages: dict[str, Stage]
    members: dict[str, list[uuid.UUID]]
    rounds: dict[str, uuid.UUID]


@dataclass(frozen=True, slots=True)
class League:
    stage_id: uuid.UUID
    members: list[uuid.UUID]


async def _members(session: AsyncSession, stage_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(StageMembership.participation_id)
        .where(StageMembership.stage_id == stage_id)
        .order_by(StageMembership.created_at, StageMembership.participation_id)
    )
    return list(rows)


async def make_cup_fixtures(session: AsyncSession) -> Cup:
    season, stages = await make_cup(session)
    members = {slug: await _members(session, stage.id) for slug, stage in stages.items()}
    rounds = {
        row.stage_id: row.id
        for row in await session.scalars(
            select(Round).where(Round.stage_id.in_([stage.id for stage in stages.values()]))
        )
    }
    return Cup(
        season=season,
        stages=stages,
        members=members,
        rounds={slug: rounds[stage.id] for slug, stage in stages.items() if stage.id in rounds},
    )


async def make_league(session: AsyncSession, clubs: int = 4, label: str = "2031") -> League:
    season = await make_season(session, config=league_config(clubs, relegated=1), label=label)
    stage = await catalog_service.create_stage(
        session, season_id=season.id, slug="pontos-corridos", name="Pontos corridos",
        type=StageType.LEAGUE, sequence=1,
    )  # fmt: skip
    participations = await make_participations(session, season, clubs)
    for participation_id in participations:
        await catalog_service.add_stage_member(
            session, stage_id=stage.id, participation_id=participation_id
        )
    return League(stage_id=stage.id, members=participations)


def scheduled() -> MatchState:
    return MatchState(
        status=MatchStatus.SCHEDULED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=KICKOFF,
        local_date=date(2031, 8, 8),
    )


def finished(
    home: int,
    away: int,
    *,
    extra: Score | None = None,
    penalties: Score | None = None,
    counted: bool = True,
) -> MatchState:
    return MatchState(
        status=MatchStatus.FINISHED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=KICKOFF,
        local_date=date(2031, 8, 8),
        regular=Score(home, away),
        extra_time=extra,
        penalties=penalties,
        counted=counted,
    )


async def publish(
    session: AsyncSession,
    *changes: NewMatch | MatchUpdate,
    cause: ReleaseCause = ReleaseCause.MANUAL,
    adjustments: tuple[AdjustmentChange, ...] = (),
) -> PublishResult:
    return await publish_release(
        session, cause=cause, created_by=CREATED_BY, changes=changes, adjustments=adjustments
    )


DECIDED_ON = date(2031, 9, 1)


def deduction(
    stage_id: uuid.UUID, participation_id: uuid.UUID, points: int = -3, **kwargs: Any
) -> NewAdjustment:
    """A fictional disciplinary decision."""
    return NewAdjustment(
        stage_id=stage_id,
        participation_id=participation_id,
        points=points,
        reason=kwargs.pop("reason", "Fictional disciplinary decision"),
        effective_on=kwargs.pop("effective_on", DECIDED_ON),
        **kwargs,
    )


async def adjust(session: AsyncSession, *adjustments: AdjustmentChange) -> list[uuid.UUID]:
    result = await publish(session, adjustments=adjustments)
    assert result.release is not None
    return result.adjustment_ids


async def create_match(
    session: AsyncSession,
    stage_id: uuid.UUID,
    home: uuid.UUID,
    away: uuid.UUID,
    state: MatchState | None = None,
    *,
    round_id: uuid.UUID | None = None,
    leg: int | None = None,
    slot: str | None = None,
) -> uuid.UUID:
    result = await publish(
        session,
        NewMatch(
            stage_id=stage_id, home_participation_id=home, away_participation_id=away,
            state=state or scheduled(), observed_at=OBSERVED, round_id=round_id, leg=leg,
            slot=slot,
        ),
    )  # fmt: skip
    assert result.release is not None
    return result.match_ids[0]


def update(match_id: uuid.UUID, expected_version: int, state: MatchState) -> MatchUpdate:
    return MatchUpdate(
        match_id=match_id, expected_version=expected_version, state=state, observed_at=OBSERVED
    )
