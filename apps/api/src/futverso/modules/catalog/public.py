"""Read facade of the catalog for other modules (architecture §3).

Other modules never import the catalog's repository, service, queries or rules: they read
what they need through these functions, which return frozen dataclasses.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from futverso.modules.catalog.models import Season, Stage, StageType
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
