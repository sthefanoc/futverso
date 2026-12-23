"""Fictional competition-structure builders shared by the structure tests (02.2a/02.2b)."""

import uuid
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import repository, service
from futverso.modules.catalog.models import (
    CompetitionCategory,
    Ruleset,
    Season,
    SeasonStatus,
    Stage,
    StageType,
)
from tests.fixtures.catalog import (
    COUNTRY,
    REGULATION_URI,
    group_config,
    knockout_config,
    valid_config,
)


async def make_ruleset(
    session: AsyncSession, competition_id: uuid.UUID, version: str, config: dict[str, Any]
) -> Ruleset:
    return await service.register_ruleset(
        session, competition_id=competition_id, version=version, config=config,
        regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
    )  # fmt: skip


async def make_season(
    session: AsyncSession,
    *,
    slug: str = "liga-ficticia",
    category: CompetitionCategory = CompetitionCategory.LEAGUE,
    config: dict[str, Any] | None = None,
    label: str = "2031",
) -> Season:
    competition = await repository.get_competition_by_slug(session, slug)
    if competition is None:
        competition = await service.create_competition(
            session, slug=slug, name="Competição Fictícia", country_code=COUNTRY,
            category=category, level=1,
        )  # fmt: skip
    ruleset = await make_ruleset(session, competition.id, f"{label}-v1", config or valid_config())
    return await service.create_season(
        session, competition_id=competition.id, label=label, ruleset_id=ruleset.id,
        status=SeasonStatus.SCHEDULED,
    )  # fmt: skip


async def make_participations(session: AsyncSession, season: Season, clubs: int) -> list[uuid.UUID]:
    season_id = season.id
    ids: list[uuid.UUID] = []
    for index in range(1, clubs + 1):
        club = await service.create_club(
            session, slug=f"clube-ficticio-{uuid.uuid4().hex[:8]}-{index}",
            canonical_name=f"Clube Fictício {index}", country_code=COUNTRY,
        )  # fmt: skip
        participation = await service.create_participation(
            session, season_id=season_id, club_id=club.id
        )
        ids.append(participation.id)
    return ids


async def make_cup(session: AsyncSession) -> tuple[Season, dict[str, Stage]]:
    """Group stage (16 clubs, groups A-D) -> two-legged quarter-finals -> one-leg final."""
    season = await make_season(
        session, slug="copa-imaginaria", category=CompetitionCategory.CUP, config=valid_config()
    )
    groups = await make_ruleset(
        session, season.competition_id, "grupos-v1", group_config("quartas-de-final")
    )
    two_legs = await make_ruleset(
        session, season.competition_id, "mata-mata-v1", knockout_config(2)
    )
    one_leg = await make_ruleset(session, season.competition_id, "final-v1", knockout_config(1))
    stages = {
        slug: await service.create_stage(
            session,
            season_id=season.id,
            slug=slug,
            name=name,
            type=stage_type,
            sequence=sequence,
            ruleset_id=ruleset_id,
        )
        for slug, name, stage_type, sequence, ruleset_id in [
            ("fase-de-grupos", "Fase de grupos", StageType.GROUP, 1, groups.id),
            ("quartas-de-final", "Quartas de final", StageType.KNOCKOUT, 2, two_legs.id),
            ("final", "Final", StageType.KNOCKOUT, 3, one_leg.id),
        ]
    }
    participations = await make_participations(session, season, 16)
    for index, participation_id in enumerate(participations):
        await service.add_stage_member(
            session, stage_id=stages["fase-de-grupos"].id, participation_id=participation_id,
            group_code="ABCD"[index // 4],
        )  # fmt: skip
    for participation_id in participations[::2]:
        await service.add_stage_member(
            session, stage_id=stages["quartas-de-final"].id, participation_id=participation_id
        )
    for participation_id in participations[:2]:
        await service.add_stage_member(
            session, stage_id=stages["final"].id, participation_id=participation_id
        )
    await service.create_round(
        session, stage_id=stages["quartas-de-final"].id, sequence=1,
        label="Ida e volta - Quartas", start_date=date(2031, 8, 1), end_date=date(2031, 8, 8),
    )  # fmt: skip
    await service.create_round(session, stage_id=stages["final"].id, sequence=1, label="Final")
    return season, stages
