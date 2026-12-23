"""Competition structure services against PostgreSQL (fictional data only)."""

import uuid
from datetime import date
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import repository, service
from futverso.modules.catalog.errors import (
    CatalogValidationError,
    InvalidGroupAssignmentError,
    MembershipConflictError,
    ParticipationConflictError,
    RoundNumberConflictError,
    RulesetCompetitionMismatchError,
    SeasonMismatchError,
    SequenceConflictError,
    SlugConflictError,
    UnknownReferenceError,
)
from futverso.modules.catalog.models import (
    CompetitionCategory,
    ParticipationStatus,
    Round,
    Ruleset,
    Season,
    SeasonStatus,
    Stage,
    StageMembership,
    StageType,
)
from futverso.modules.catalog.structure import StructureIssueCode
from tests.fixtures.catalog import (
    COUNTRY,
    REGULATION_URI,
    group_config,
    knockout_config,
    league_config,
    round_robin_rounds,
    valid_config,
)


async def _ruleset(
    session: AsyncSession, competition_id: uuid.UUID, version: str, config: dict[str, Any]
) -> Ruleset:
    return await service.register_ruleset(
        session, competition_id=competition_id, version=version, config=config,
        regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
    )  # fmt: skip


async def _season(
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
    ruleset = await _ruleset(session, competition.id, f"{label}-v1", config or valid_config())
    return await service.create_season(
        session, competition_id=competition.id, label=label, ruleset_id=ruleset.id,
        status=SeasonStatus.SCHEDULED,
    )  # fmt: skip


async def _participations(session: AsyncSession, season: Season, clubs: int) -> list[uuid.UUID]:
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


async def _count(session: AsyncSession, model: type[Any], **where: uuid.UUID) -> int:
    query = select(func.count()).select_from(model)
    for column, value in where.items():
        query = query.where(getattr(model, column) == value)
    return int(await session.scalar(query) or 0)


@pytest.mark.parametrize("clubs", [24, 22, 20])
async def test_league_sizes_are_data(session: AsyncSession, clubs: int) -> None:
    season = await _season(session, config=league_config(clubs))
    stage = await service.create_stage(
        session, season_id=season.id, slug="pontos-corridos", name="Pontos corridos",
        type=StageType.LEAGUE, sequence=1,
    )  # fmt: skip
    for participation_id in await _participations(session, season, clubs):
        await service.add_stage_member(
            session, stage_id=stage.id, participation_id=participation_id
        )
    for sequence in range(1, round_robin_rounds(clubs) + 1):
        await service.create_round(
            session, stage_id=stage.id, sequence=sequence, number=sequence,
            label=f"Rodada {sequence}",
        )  # fmt: skip

    assert await _count(session, StageMembership, stage_id=stage.id) == clubs
    assert await _count(session, Round, stage_id=stage.id) == {24: 46, 22: 42, 20: 38}[clubs]
    assert await service.check_season_structure(session, season.id) == []


async def _cup(session: AsyncSession) -> tuple[Season, dict[str, Stage]]:
    """Group stage (16 clubs, groups A-D) -> two-legged quarter-finals -> one-leg final."""
    season = await _season(
        session, slug="copa-imaginaria", category=CompetitionCategory.CUP, config=valid_config()
    )
    groups = await _ruleset(
        session, season.competition_id, "grupos-v1", group_config("quartas-de-final")
    )
    two_legs = await _ruleset(session, season.competition_id, "mata-mata-v1", knockout_config(2))
    one_leg = await _ruleset(session, season.competition_id, "final-v1", knockout_config(1))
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
    participations = await _participations(session, season, 16)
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


async def test_group_stage_then_knockout_validates_cleanly(session: AsyncSession) -> None:
    season, stages = await _cup(session)
    assert await service.check_season_structure(session, season.id) == []
    members = await repository.count_stage_members(session, season.id)
    group_sizes = {
        group: count
        for stage_id, group, count in members
        if stage_id == stages["fase-de-grupos"].id
    }
    assert group_sizes == {"A": 4, "B": 4, "C": 4, "D": 4}


async def test_stage_ruleset_inherits_or_overrides(session: AsyncSession) -> None:
    season = await _season(session)
    override = await _ruleset(session, season.competition_id, "playoff-v1", knockout_config(2))
    inherited = await service.create_stage(
        session, season_id=season.id, slug="liga", name="Liga", type=StageType.LEAGUE, sequence=1
    )
    overridden = await service.create_stage(
        session, season_id=season.id, slug="playoff", name="Playoff", type=StageType.PLAYOFF,
        sequence=2, ruleset_id=override.id,
    )  # fmt: skip
    stages = {
        stage.slug: stage for stage in await repository.list_season_stages(session, season.id)
    }
    assert stages["liga"].id == inherited.id
    assert stages["liga"].ruleset_override is None
    assert stages["playoff"].id == overridden.id
    assert stages["playoff"].ruleset_override is not None
    assert stages["playoff"].ruleset_override.version == "playoff-v1"

    other = await _season(session, slug="copa-imaginaria", category=CompetitionCategory.CUP)
    with pytest.raises(RulesetCompetitionMismatchError):
        await service.create_stage(
            session, season_id=other.id, slug="final", name="Final", type=StageType.KNOCKOUT,
            sequence=1, ruleset_id=override.id,
        )  # fmt: skip


async def test_stage_errors(session: AsyncSession) -> None:
    season = await _season(session)
    season_id = season.id
    with pytest.raises(UnknownReferenceError):
        await service.create_stage(
            session, season_id=uuid.uuid4(), slug="liga", name="Liga", type=StageType.LEAGUE,
            sequence=1,
        )  # fmt: skip
    await service.create_stage(
        session, season_id=season_id, slug="liga", name="Liga", type=StageType.LEAGUE, sequence=1
    )
    with pytest.raises(SlugConflictError) as slug_conflict:
        await service.create_stage(
            session, season_id=season_id, slug="liga", name="Liga", type=StageType.LEAGUE,
            sequence=2,
        )  # fmt: skip
    assert "liga" not in slug_conflict.value.detail
    with pytest.raises(SequenceConflictError):
        await service.create_stage(
            session, season_id=season_id, slug="outra", name="Outra", type=StageType.LEAGUE,
            sequence=1,
        )  # fmt: skip
    # The same stage slug in another season is fine.
    next_season = await _season(session, label="2032")
    assert await service.create_stage(
        session, season_id=next_season.id, slug="liga", name="Liga", type=StageType.LEAGUE,
        sequence=1,
    )  # fmt: skip
    with pytest.raises(CatalogValidationError):
        await service.create_stage(
            session, season_id=season_id, slug="Bad Slug", name="Liga", type=StageType.LEAGUE,
            sequence=3,
        )  # fmt: skip


async def test_round_errors(session: AsyncSession) -> None:
    season = await _season(session)
    stage = await service.create_stage(
        session, season_id=season.id, slug="liga", name="Liga", type=StageType.LEAGUE, sequence=1
    )
    stage_id = stage.id
    await service.create_round(session, stage_id=stage_id, sequence=1, number=1, label="Rodada 1")
    # Unnumbered rounds may repeat a NULL number.
    await service.create_round(session, stage_id=stage_id, sequence=2, label="Extra A")
    await service.create_round(session, stage_id=stage_id, sequence=3, label="Extra B")
    with pytest.raises(SequenceConflictError):
        await service.create_round(session, stage_id=stage_id, sequence=1, label="Rodada")
    with pytest.raises(RoundNumberConflictError):
        await service.create_round(session, stage_id=stage_id, sequence=4, number=1, label="R")
    with pytest.raises(UnknownReferenceError):
        await service.create_round(session, stage_id=uuid.uuid4(), sequence=1, label="Rodada 1")
    with pytest.raises(CatalogValidationError):
        await service.create_round(
            session, stage_id=stage_id, sequence=5, label="R",
            start_date=date(2031, 5, 2), end_date=date(2031, 5, 1),
        )  # fmt: skip


async def test_participation_lifecycle(session: AsyncSession) -> None:
    season = await _season(session)
    season_id = season.id
    stage = await service.create_stage(
        session, season_id=season_id, slug="liga", name="Liga", type=StageType.LEAGUE, sequence=1
    )
    [participation_id] = await _participations(session, season, 1)
    await service.add_stage_member(session, stage_id=stage.id, participation_id=participation_id)
    participation = await repository.get_participation(session, participation_id)
    assert participation is not None
    club_id = participation.club_id

    with pytest.raises(ParticipationConflictError):
        await service.create_participation(session, season_id=season_id, club_id=club_id)
    with pytest.raises(CatalogValidationError):
        await service.create_participation(
            session, season_id=season_id, club_id=club_id, left_on=date(2031, 6, 1)
        )
    with pytest.raises(UnknownReferenceError):
        await service.create_participation(session, season_id=uuid.uuid4(), club_id=club_id)
    with pytest.raises(UnknownReferenceError):
        await service.create_participation(session, season_id=season_id, club_id=uuid.uuid4())

    withdrawn = await service.set_participation_status(
        session, participation_id=participation_id, status=ParticipationStatus.WITHDRAWN,
        left_on=date(2031, 6, 1),
    )  # fmt: skip
    assert (withdrawn.status, withdrawn.left_on) == ("withdrawn", date(2031, 6, 1))
    # The membership stays: history keeps clubs that played and then left.
    assert await _count(session, StageMembership, participation_id=participation_id) == 1
    with pytest.raises(CatalogValidationError):
        await service.set_participation_status(
            session, participation_id=participation_id, status=ParticipationStatus.ACTIVE,
            left_on=date(2031, 6, 1),
        )  # fmt: skip
    with pytest.raises(UnknownReferenceError):
        await service.set_participation_status(
            session, participation_id=uuid.uuid4(), status=ParticipationStatus.EXCLUDED
        )
    # A club may take part in two seasons of the same competition.
    next_season = await _season(session, label="2032")
    assert await service.create_participation(session, season_id=next_season.id, club_id=club_id)


async def test_membership_rules(session: AsyncSession) -> None:
    season = await _season(session)
    league = await service.create_stage(
        session, season_id=season.id, slug="liga", name="Liga", type=StageType.LEAGUE, sequence=1
    )
    league_id = league.id
    groups = await service.create_stage(
        session, season_id=season.id, slug="grupos", name="Grupos", type=StageType.GROUP,
        sequence=2,
    )  # fmt: skip
    groups_id = groups.id
    [first, second] = await _participations(session, season, 2)

    with pytest.raises(InvalidGroupAssignmentError):
        await service.add_stage_member(
            session, stage_id=league_id, participation_id=first, group_code="A"
        )
    with pytest.raises(InvalidGroupAssignmentError):
        await service.add_stage_member(session, stage_id=groups_id, participation_id=first)
    await service.add_stage_member(session, stage_id=league_id, participation_id=first)
    # The same participation may be a member of several stages.
    await service.add_stage_member(
        session, stage_id=groups_id, participation_id=first, group_code="A"
    )
    with pytest.raises(MembershipConflictError):
        await service.add_stage_member(session, stage_id=league_id, participation_id=first)
    with pytest.raises(UnknownReferenceError):
        await service.add_stage_member(session, stage_id=uuid.uuid4(), participation_id=second)
    with pytest.raises(UnknownReferenceError):
        await service.add_stage_member(session, stage_id=league_id, participation_id=uuid.uuid4())
    with pytest.raises(CatalogValidationError):
        await service.add_stage_member(
            session, stage_id=groups_id, participation_id=second, group_code="a"
        )

    other_season = await _season(session, label="2032")
    [foreign] = await _participations(session, other_season, 1)
    with pytest.raises(SeasonMismatchError):
        await service.add_stage_member(session, stage_id=league_id, participation_id=foreign)


async def test_venues_allow_homonyms(session: AsyncSession) -> None:
    for slug in ("arena-ficticia-aa", "arena-ficticia-bb"):
        venue = await service.create_venue(
            session, slug=slug, name="Arena Fictícia", country_code=COUNTRY, city="Cidade",
            state_code="AA",
        )  # fmt: skip
        assert venue.created_at.tzinfo is not None
    with pytest.raises(SlugConflictError):
        await service.create_venue(
            session, slug="arena-ficticia-aa", name="Outra", country_code=COUNTRY
        )


async def _issue_codes(session: AsyncSession, season: Season) -> list[StructureIssueCode]:
    return [issue.code for issue in await service.check_season_structure(session, season.id)]


async def test_structure_issue_unknown_and_earlier_targets(session: AsyncSession) -> None:
    season = await _season(session, slug="copa-imaginaria", category=CompetitionCategory.CUP)
    two_legs = await _ruleset(session, season.competition_id, "mata-v1", knockout_config(2))
    to_missing = await _ruleset(
        session, season.competition_id, "grupos-v1", group_config("fase-inexistente")
    )
    to_earlier = await _ruleset(
        session, season.competition_id, "grupos-v2", group_config("oitavas")
    )
    await service.create_stage(
        session, season_id=season.id, slug="oitavas", name="Oitavas", type=StageType.KNOCKOUT,
        sequence=1, ruleset_id=two_legs.id,
    )  # fmt: skip
    for slug, sequence, ruleset_id in [
        ("grupo-x", 2, to_missing.id),
        ("grupo-y", 3, to_earlier.id),
    ]:
        await service.create_stage(
            session, season_id=season.id, slug=slug, name="Grupos", type=StageType.GROUP,
            sequence=sequence, ruleset_id=ruleset_id,
        )  # fmt: skip
    issues = await service.check_season_structure(session, season.id)
    by_stage = {(issue.stage_slug, issue.code) for issue in issues}
    # Empty group stages also report ADVANCEMENT_BEYOND_MEMBERS (0 members ranked).
    assert ("grupo-x", StructureIssueCode.UNKNOWN_TARGET_STAGE) in by_stage
    assert ("grupo-y", StructureIssueCode.TARGET_NOT_LATER) in by_stage
    assert {issue.stage_slug for issue in issues} == {"grupo-x", "grupo-y"}
    assert all("grupo" not in issue.detail for issue in issues)


async def test_structure_issue_missing_group_and_knockout_rules(session: AsyncSession) -> None:
    season = await _season(session)  # valid_config: no group handling, no knockout rules
    await service.create_stage(
        session, season_id=season.id, slug="grupos", name="Grupos", type=StageType.GROUP,
        sequence=1,
    )  # fmt: skip
    await service.create_stage(
        session, season_id=season.id, slug="playoff", name="Playoff", type=StageType.PLAYOFF,
        sequence=2,
    )  # fmt: skip
    assert await _issue_codes(session, season) == [
        StructureIssueCode.GROUP_STAGE_WITHOUT_GROUP_HANDLING,
        StructureIssueCode.KNOCKOUT_STAGE_WITHOUT_KNOCKOUT_RULES,
    ]


async def test_structure_issue_advancement_beyond_smallest_group(session: AsyncSession) -> None:
    season, stages = await _cup(session)
    assert await _issue_codes(session, season) == []
    # A fifth club in group E alone: the top 2 of a one-club group cannot advance.
    [extra] = await _participations(session, season, 1)
    await service.add_stage_member(
        session, stage_id=stages["fase-de-grupos"].id, participation_id=extra, group_code="E"
    )
    assert await _issue_codes(session, season) == [StructureIssueCode.ADVANCEMENT_BEYOND_MEMBERS]


async def test_shared_ruleset_reports_only_the_season_missing_the_target(
    session: AsyncSession,
) -> None:
    complete = await _season(session, config=group_config("quartas"), label="2031")
    incomplete = await _season(session, config=group_config("quartas"), label="2032")
    for season in (complete, incomplete):
        stage = await service.create_stage(
            session, season_id=season.id, slug="grupos", name="Grupos", type=StageType.GROUP,
            sequence=1,
        )  # fmt: skip
        for index, participation_id in enumerate(await _participations(session, season, 4)):
            await service.add_stage_member(
                session, stage_id=stage.id, participation_id=participation_id,
                group_code="AB"[index // 2],
            )  # fmt: skip
    quarters = await _ruleset(session, complete.competition_id, "quartas-v1", knockout_config(2))
    await service.create_stage(
        session, season_id=complete.id, slug="quartas", name="Quartas", type=StageType.KNOCKOUT,
        sequence=2, ruleset_id=quarters.id,
    )  # fmt: skip
    assert await _issue_codes(session, complete) == []
    assert await _issue_codes(session, incomplete) == [StructureIssueCode.UNKNOWN_TARGET_STAGE]


async def test_check_unknown_season(session: AsyncSession) -> None:
    with pytest.raises(UnknownReferenceError):
        await service.check_season_structure(session, uuid.uuid4())
