"""Catalog services against PostgreSQL: constraints become fixed-text domain errors."""

import asyncio
import uuid
from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import repository, service
from futverso.modules.catalog.errors import (
    AliasConflictError,
    CatalogValidationError,
    InvalidRulesetError,
    RulesetCompetitionMismatchError,
    SeasonLabelConflictError,
    SlugConflictError,
    UnknownReferenceError,
    VersionConflictError,
)
from futverso.modules.catalog.models import (
    Club,
    Competition,
    CompetitionCategory,
    Ruleset,
    Season,
    SeasonStatus,
)
from futverso.modules.catalog.rules import parse_ruleset_config, ruleset_checksum
from tests.fixtures.catalog import COUNTRY, REGULATION_URI, valid_config


async def _competition(session: AsyncSession, slug: str = "liga-ficticia") -> Competition:
    return await service.create_competition(
        session, slug=slug, name="Liga Fictícia", country_code=COUNTRY,
        category=CompetitionCategory.LEAGUE, level=1,
    )  # fmt: skip


async def _ruleset(
    session: AsyncSession, competition: Competition, version: str = "2031-v1"
) -> Ruleset:
    return await service.register_ruleset(
        session, competition_id=competition.id, version=version, config=valid_config(),
        regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
    )  # fmt: skip


async def _club(session: AsyncSession, slug: str, name: str = "Estrela Fictícia FC") -> Club:
    return await service.create_club(
        session, slug=slug, canonical_name=name, country_code=COUNTRY, state_code="AA"
    )


async def test_full_catalog_round_trip(session: AsyncSession) -> None:
    competition = await _competition(session)
    ruleset = await _ruleset(session, competition)
    season = await service.create_season(
        session, competition_id=competition.id, label="2031", ruleset_id=ruleset.id,
        status=SeasonStatus.SCHEDULED, start_date=date(2031, 4, 1), end_date=date(2031, 12, 6),
    )  # fmt: skip
    assert competition.created_at.tzinfo is not None
    assert ruleset.created_at.tzinfo is not None

    loaded = await repository.get_season(session, season.id)
    assert loaded is not None
    assert loaded.competition.slug == "liga-ficticia"
    assert loaded.ruleset.version == "2031-v1"
    assert await repository.get_competition_by_slug(session, "liga-ficticia") is not None
    assert await repository.get_competition(session, competition.id) is not None
    assert await repository.get_ruleset(session, ruleset.id) is not None


async def test_stored_checksum_matches_the_config_read_back(session: AsyncSession) -> None:
    ruleset = await _ruleset(session, await _competition(session))
    session.expunge_all()
    stored = await session.scalar(select(Ruleset).where(Ruleset.id == ruleset.id))
    assert stored is not None
    assert stored.checksum == ruleset_checksum(parse_ruleset_config(stored.config))


async def test_register_ruleset_is_idempotent(session: AsyncSession) -> None:
    competition = await _competition(session)
    first = await _ruleset(session, competition)
    second = await _ruleset(session, competition)
    assert first.id == second.id


async def test_register_ruleset_version_conflict(session: AsyncSession) -> None:
    competition = await _competition(session)
    competition_id = competition.id
    await _ruleset(session, competition)
    changed = valid_config()
    changed["scoring"]["win"] = 2
    with pytest.raises(VersionConflictError) as caught:
        await service.register_ruleset(
            session, competition_id=competition.id, version="2031-v1", config=changed,
            regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
        )  # fmt: skip
    assert caught.value.status == 409
    with pytest.raises(VersionConflictError):
        await service.register_ruleset(
            session, competition_id=competition_id, version="2031-v1", config=valid_config(),
            regulation_uri="https://regulations.example/other.pdf",
            effective_from=date(2031, 1, 1),
        )  # fmt: skip


async def test_concurrent_identical_registration_returns_one_row(
    migrated_database_url: str, session: AsyncSession
) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    from futverso.core.db import create_sessionmaker

    competition = await _competition(session)
    engine = create_async_engine(migrated_database_url, hide_parameters=True)
    factory = create_sessionmaker(engine)
    try:

        async def register() -> uuid.UUID:
            async with factory() as other:
                return (await _ruleset(other, competition)).id

        ids = await asyncio.gather(*(register() for _ in range(4)))
    finally:
        await engine.dispose()
    assert len(set(ids)) == 1


async def test_invalid_ruleset_writes_nothing(session: AsyncSession) -> None:
    competition = await _competition(session)
    broken = valid_config()
    broken["tie_breakers"] = ["draw_lots", "wins"]
    with pytest.raises(InvalidRulesetError):
        await service.register_ruleset(
            session, competition_id=competition.id, version="2031-v1", config=broken,
            regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
        )  # fmt: skip
    assert await session.scalar(text("SELECT count(*) FROM ruleset")) == 0


async def test_ruleset_for_unknown_competition(session: AsyncSession) -> None:
    with pytest.raises(UnknownReferenceError):
        await service.register_ruleset(
            session, competition_id=uuid.uuid4(), version="2031-v1", config=valid_config(),
            regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
        )  # fmt: skip


async def test_orm_cannot_modify_a_ruleset(session: AsyncSession) -> None:
    ruleset = await _ruleset(session, await _competition(session))
    ruleset_id = ruleset.id
    ruleset.regulation_uri = "https://regulations.example/other.pdf"
    with pytest.raises(IntegrityError) as caught:
        await session.commit()
    assert getattr(caught.value.orig, "sqlstate", None) == "23000"
    await session.rollback()
    await session.delete(await session.get(Ruleset, ruleset_id))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_slug_conflicts_do_not_echo_the_slug(session: AsyncSession) -> None:
    await _competition(session, "liga-ficticia")
    with pytest.raises(SlugConflictError) as caught:
        await _competition(session, "liga-ficticia")
    assert "liga-ficticia" not in caught.value.detail
    await _club(session, "estrela-ficticia")
    with pytest.raises(SlugConflictError):
        await _club(session, "estrela-ficticia")


async def test_season_rules(session: AsyncSession) -> None:
    first = await _competition(session, "liga-ficticia")
    second = await _competition(session, "copa-imaginaria")
    # A failed service call rolls back, which expires loaded objects: keep plain ids.
    first_id, second_id = first.id, second.id
    first_ruleset = (await _ruleset(session, first)).id
    second_ruleset = (await _ruleset(session, second)).id

    async def season(
        competition_id: uuid.UUID, ruleset_id: uuid.UUID, label: str = "2031"
    ) -> Season:
        return await service.create_season(
            session, competition_id=competition_id, label=label, ruleset_id=ruleset_id,
            status=SeasonStatus.SCHEDULED,
        )  # fmt: skip

    await season(first_id, first_ruleset)
    await season(second_id, second_ruleset)  # same label, other competition
    with pytest.raises(SeasonLabelConflictError):
        await season(first_id, first_ruleset)
    with pytest.raises(RulesetCompetitionMismatchError):
        await season(first_id, second_ruleset, "2032")
    with pytest.raises(CatalogValidationError):
        await season(first_id, first_ruleset, "bad label!")
    with pytest.raises(CatalogValidationError):
        await season(first_id, first_ruleset, "x" * 33)  # longer than the column
    with pytest.raises(CatalogValidationError):
        await service.create_season(
            session, competition_id=first_id, label="2033", ruleset_id=first_ruleset,
            status=SeasonStatus.SCHEDULED, start_date=date(2033, 5, 1), end_date=date(2033, 4, 1),
        )  # fmt: skip


async def test_homonyms_and_aliases(session: AsyncSession) -> None:
    first = await _club(session, "estrela-ficticia-aa")
    second = await _club(session, "estrela-ficticia-bb")
    imaginario = await _club(session, "clube-atletico-imaginario", "Clube Atlético Imaginário")
    first_id, imaginario_id = first.id, imaginario.id
    for club in (first, second):
        await service.add_club_alias(session, club_id=club.id, name="Estrela Fictícia")
    await service.add_club_alias(
        session, club_id=imaginario.id, name="CA Imaginário", valid_from=date(2031, 1, 1)
    )
    await service.add_club_alias(
        session, club_id=imaginario.id, name="Imaginario", valid_to=date(2030, 12, 31)
    )

    homonyms = await repository.find_clubs_by_alias(session, "estrela ficticia")
    assert [club.slug for club in homonyms] == ["estrela-ficticia-aa", "estrela-ficticia-bb"]

    assert await repository.find_clubs_by_alias(session, "ca imaginario", date(2030, 6, 1)) == []
    found = await repository.find_clubs_by_alias(session, "ca imaginario", date(2031, 1, 1))
    assert [club.id for club in found] == [imaginario.id]
    assert len(await repository.find_clubs_by_alias(session, "imaginario", date(2030, 12, 31))) == 1
    assert await repository.find_clubs_by_alias(session, "imaginario", date(2031, 1, 1)) == []

    with pytest.raises(AliasConflictError):
        await service.add_club_alias(session, club_id=first_id, name="ESTRELA ficticia")

    session.expunge_all()
    loaded = await repository.get_club(session, imaginario_id)
    assert loaded is not None
    assert [alias.name for alias in loaded.aliases] == ["Imaginario", "CA Imaginário"]


async def test_alias_validation(session: AsyncSession) -> None:
    club_id = (await _club(session, "estrela-ficticia")).id
    with pytest.raises(CatalogValidationError):
        await service.add_club_alias(session, club_id=club_id, name="--")
    with pytest.raises(CatalogValidationError):
        await service.add_club_alias(
            session, club_id=club_id, name="Estrela",
            valid_from=date(2031, 2, 1), valid_to=date(2031, 1, 1),
        )  # fmt: skip
    with pytest.raises(UnknownReferenceError):
        await service.add_club_alias(session, club_id=uuid.uuid4(), name="Estrela")


async def test_updated_at_advances(session: AsyncSession) -> None:
    club = await _club(session, "estrela-ficticia")
    before = club.updated_at
    await asyncio.sleep(0.01)
    club.active = False
    await session.commit()
    assert club.updated_at > before
    assert club.created_at == before
