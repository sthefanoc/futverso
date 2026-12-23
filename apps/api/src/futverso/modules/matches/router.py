"""Match read endpoints (public, read-only). Routers call ``queries`` only."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from futverso.core.db import SessionDep
from futverso.core.errors import problem_responses
from futverso.modules.matches import queries
from futverso.modules.matches.schemas import Match, MatchList, MatchListQuery

router = APIRouter(tags=["matches"])


@router.get(
    "/matches",
    response_model=MatchList,
    responses=problem_responses(400),
    summary="List matches",
)
async def list_matches(session: SessionDep, query: Annotated[MatchListQuery, Query()]) -> MatchList:
    """Matches in kickoff order with their current revision, paginated by cursor.

    Matches with a date but no time follow the timed matches of that day; matches with no
    known date come last. `from`/`to` filter on the local date, so they exclude matches
    with no known date. Unknown filter ids return an empty list.
    """
    page = await queries.list_matches(
        session,
        queries.MatchQuery(
            season_id=query.season_id,
            stage_id=query.stage_id,
            round_id=query.round_id,
            club_id=query.club_id,
            status=query.status,
            date_from=query.from_,
            date_to=query.to,
        ),
        limit=query.limit,
        cursor=query.cursor,
    )
    return MatchList.build(page, query.limit)


@router.get(
    "/matches/{match_id}",
    response_model=Match,
    responses=problem_responses(404),
    summary="Get a match",
)
async def get_match(session: SessionDep, match_id: uuid.UUID) -> Match:
    return Match.build(await queries.get_match(session, match_id))
