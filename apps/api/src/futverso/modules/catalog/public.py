"""Read facade of the catalog for other modules (architecture §3).

Other modules never import the catalog's repository, service, queries or rules: they read
what they need through these functions, which return frozen dataclasses.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from futverso.modules.catalog.models import (
    Club,
    Competition,
    Participation,
    Round,
    Season,
    Stage,
    StageType,
    Venue,
)
from futverso.modules.catalog.rules import parse_ruleset_config


@dataclass(frozen=True, slots=True)
class KnockoutRules:
    legs: int
    away_goals: bool
    extra_time: bool
    penalty_shootout: bool


@dataclass(frozen=True, slots=True)
class StageContext:
    """A stage with the knockout rules of its effective ruleset (override, else season)."""

    id: uuid.UUID
    season_id: uuid.UUID
    type: StageType
    knockout: KnockoutRules | None


async def stage_context(session: AsyncSession, stage_id: uuid.UUID) -> StageContext | None:
    """The stage and its effective knockout rules, or ``None`` when the stage is unknown."""
    stage = await session.scalar(
        select(Stage)
        .where(Stage.id == stage_id)
        .options(
            selectinload(Stage.ruleset_override),
            selectinload(Stage.season).selectinload(Season.ruleset),
        )
    )
    if stage is None:
        return None
    ruleset = stage.ruleset_override or stage.season.ruleset
    knockout = parse_ruleset_config(ruleset.config).knockout
    return StageContext(
        id=stage.id,
        season_id=stage.season_id,
        type=StageType(stage.type),
        knockout=None
        if knockout is None
        else KnockoutRules(
            legs=knockout.legs,
            away_goals=knockout.away_goals,
            extra_time=knockout.extra_time,
            penalty_shootout=knockout.penalty_shootout,
        ),
    )


async def club_ids_for_participations(
    session: AsyncSession, participation_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """``participation_id -> club_id`` for the given participations, in one query."""
    if not participation_ids:
        return {}
    rows = await session.execute(
        select(Participation.id, Participation.club_id).where(
            Participation.id.in_(set(participation_ids))
        )
    )
    return {participation_id: club_id for participation_id, club_id in rows}


async def participation_ids_for_club(session: AsyncSession, club_id: uuid.UUID) -> list[uuid.UUID]:
    """Every participation of the club, in any season (empty for an unknown club)."""
    rows = await session.scalars(
        select(Participation.id).where(Participation.club_id == club_id).order_by(Participation.id)
    )
    return list(rows)


_ENTITIES: dict[str, type[Competition | Season | Stage | Round | Club | Venue]] = {
    "competition": Competition,
    "season": Season,
    "stage": Stage,
    "round": Round,
    "club": Club,
    "venue": Venue,
}
ENTITY_TYPES = frozenset(_ENTITIES)


async def existing_ids(
    session: AsyncSession, entity_type: str, ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``ids`` that exist as ``entity_type`` (one of ``ENTITY_TYPES``)."""
    model = _ENTITIES[entity_type]
    if not ids:
        return set()
    return set(await session.scalars(select(model.id).where(model.id.in_(set(ids)))))
