"""The catalog read facade used by other modules (``catalog.public``)."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import public, service
from futverso.modules.catalog.models import StageType
from tests.integration.catalog.structure_builders import make_cup, make_season


async def test_stage_context_uses_the_override_else_the_season_ruleset(
    session: AsyncSession,
) -> None:
    season, stages = await make_cup(session)

    quarters = await public.stage_context(session, stages["quartas-de-final"].id)
    final = await public.stage_context(session, stages["final"].id)
    groups = await public.stage_context(session, stages["fase-de-grupos"].id)

    assert quarters is not None
    assert final is not None
    assert groups is not None
    assert quarters.season_id == season.id
    assert quarters.type == StageType.KNOCKOUT
    assert quarters.knockout is not None
    assert quarters.knockout.legs == 2
    assert final.knockout is not None
    assert final.knockout.legs == 1
    assert final.knockout.extra_time
    assert final.knockout.penalty_shootout
    assert groups.type == StageType.GROUP
    assert groups.knockout is None


async def test_stage_context_inherits_the_season_ruleset(session: AsyncSession) -> None:
    season = await make_season(session)
    stage = await service.create_stage(
        session, season_id=season.id, slug="pontos-corridos", name="Pontos corridos",
        type=StageType.LEAGUE, sequence=1,
    )  # fmt: skip

    context = await public.stage_context(session, stage.id)

    assert context is not None
    assert context.type == StageType.LEAGUE
    assert context.knockout is None


async def test_stage_context_of_an_unknown_stage_is_none(session: AsyncSession) -> None:
    assert await public.stage_context(session, uuid.uuid4()) is None
