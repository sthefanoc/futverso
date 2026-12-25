"""Provenance read endpoints (public, read-only; task 03.5b). Routers call ``queries`` only."""

from typing import Annotated

from fastapi import APIRouter, Query

from futverso.core.db import SessionDep
from futverso.core.errors import problem_responses
from futverso.modules.provenance import queries
from futverso.modules.provenance.schemas import SourceList, SourceQuery

router = APIRouter(tags=["sources"])


@router.get(
    "/sources",
    response_model=SourceList,
    responses=problem_responses(400),
    summary="List sources",
)
async def list_sources(session: SessionDep, query: Annotated[SourceQuery, Query()]) -> SourceList:
    """Sources approved for display, ordered by slug, paginated by cursor."""
    page = await queries.list_sources(session, limit=query.limit, cursor=query.cursor)
    return SourceList.build(page, query.limit)
