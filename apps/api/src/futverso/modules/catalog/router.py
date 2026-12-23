"""Catalog read endpoints (public, read-only). Routers call ``queries`` only."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query

from futverso.core.db import SessionDep
from futverso.core.errors import problem_responses
from futverso.modules.catalog import queries
from futverso.modules.catalog.rules import SLUG_PATTERN
from futverso.modules.catalog.schemas import (
    ClubDetail,
    ClubList,
    ClubQuery,
    Competition,
    CompetitionList,
    CompetitionQuery,
    RoundList,
    RoundQuery,
    SeasonDetail,
    SeasonList,
    SeasonQuery,
    StageList,
    StageQuery,
)

router = APIRouter(tags=["catalog"])

SlugPath = Annotated[str, Path(pattern=SLUG_PATTERN, max_length=80)]


@router.get(
    "/competitions",
    response_model=CompetitionList,
    responses=problem_responses(400),
    summary="List competitions",
)
async def list_competitions(
    session: SessionDep, query: Annotated[CompetitionQuery, Query()]
) -> CompetitionList:
    """Competitions ordered by slug, paginated by cursor."""
    page = await queries.list_competitions(
        session,
        country_code=query.country_code,
        category=query.category,
        limit=query.limit,
        cursor=query.cursor,
    )
    return CompetitionList.build(page, query.limit)


@router.get(
    "/competitions/{slug}",
    response_model=Competition,
    responses=problem_responses(404),
    summary="Get a competition",
)
async def get_competition(session: SessionDep, slug: SlugPath) -> Competition:
    return Competition.build(await queries.get_competition(session, slug))


@router.get(
    "/competitions/{slug}/seasons",
    response_model=SeasonList,
    responses=problem_responses(400, 404),
    summary="List the seasons of a competition",
)
async def list_competition_seasons(
    session: SessionDep, slug: SlugPath, query: Annotated[SeasonQuery, Query()]
) -> SeasonList:
    """Seasons ordered by label, newest first. An unknown competition is a 404."""
    page = await queries.list_competition_seasons(
        session, slug, status=query.status, limit=query.limit, cursor=query.cursor
    )
    return SeasonList.build(page, query.limit)


@router.get(
    "/seasons/{season_id}",
    response_model=SeasonDetail,
    responses=problem_responses(404),
    summary="Get a season with its ruleset",
)
async def get_season(session: SessionDep, season_id: uuid.UUID) -> SeasonDetail:
    return SeasonDetail.build(await queries.get_season(session, season_id))


@router.get(
    "/seasons/{season_id}/stages",
    response_model=StageList,
    responses=problem_responses(400, 404),
    summary="List the stages of a season",
)
async def list_season_stages(
    session: SessionDep, season_id: uuid.UUID, query: Annotated[StageQuery, Query()]
) -> StageList:
    """Stages in order of play, with their effective ruleset. An unknown season is a 404."""
    page = await queries.list_season_stages(
        session, season_id, stage_type=query.type, limit=query.limit, cursor=query.cursor
    )
    return StageList.build(page, query.limit)


@router.get(
    "/stages/{stage_id}/rounds",
    response_model=RoundList,
    responses=problem_responses(400, 404),
    summary="List the rounds of a stage",
)
async def list_stage_rounds(
    session: SessionDep, stage_id: uuid.UUID, query: Annotated[RoundQuery, Query()]
) -> RoundList:
    """Rounds in order (``sequence``). An unknown stage is a 404."""
    page = await queries.list_stage_rounds(
        session, stage_id, limit=query.limit, cursor=query.cursor
    )
    return RoundList.build(page, query.limit)


@router.get(
    "/clubs",
    response_model=ClubList,
    responses=problem_responses(400),
    summary="List clubs",
)
async def list_clubs(session: SessionDep, query: Annotated[ClubQuery, Query()]) -> ClubList:
    """Clubs ordered by slug, paginated by cursor. Homonymous clubs are separate items."""
    page = await queries.list_clubs(
        session,
        country_code=query.country_code,
        state_code=query.state_code,
        active=query.active,
        limit=query.limit,
        cursor=query.cursor,
    )
    return ClubList.build(page, query.limit)


@router.get(
    "/clubs/{club_id}",
    response_model=ClubDetail,
    responses=problem_responses(404),
    summary="Get a club with its aliases",
)
async def get_club(session: SessionDep, club_id: uuid.UUID) -> ClubDetail:
    return ClubDetail.build(await queries.get_club(session, club_id))
