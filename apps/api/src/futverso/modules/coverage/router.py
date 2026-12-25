"""Coverage read endpoint (public, read-only; task 03.5b). Routers call ``queries`` only."""

import uuid

from fastapi import APIRouter

from futverso.core.db import SessionDep
from futverso.core.errors import problem_responses
from futverso.modules.coverage import queries
from futverso.modules.coverage.schemas import SeasonCoverageResponse

router = APIRouter(tags=["coverage"])


@router.get(
    "/seasons/{season_id}/coverage",
    response_model=SeasonCoverageResponse,
    responses=problem_responses(404),
    summary="Get a season's coverage",
)
async def get_season_coverage(session: SessionDep, season_id: uuid.UUID) -> SeasonCoverageResponse:
    """What the season's data covers and lacks, and whether it is certified complete.

    Only sources approved for display are listed. An unknown season is a 404.
    """
    return SeasonCoverageResponse.build(await queries.get_season_coverage(session, season_id))
