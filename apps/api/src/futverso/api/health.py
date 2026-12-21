"""Liveness and readiness probes, mounted at the application root."""

import asyncio
import logging
from typing import Any, Literal, cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from futverso.api.deps import SettingsDep

logger = logging.getLogger("futverso.health")

router = APIRouter(prefix="/health", tags=["health"])

_NO_STORE = {"Cache-Control": "no-store"}


class LiveResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready"]


class NotReadyResponse(BaseModel):
    status: Literal["not_ready"]


_READY_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"model": NotReadyResponse, "description": "Dependencies unavailable"}
}


async def check_database(engine: AsyncEngine) -> None:
    """Run ``SELECT 1`` on a pooled connection; raises on any failure."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


@router.get("/live", response_model=LiveResponse, summary="Liveness probe")
@router.head("/live", response_model=LiveResponse, summary="Liveness probe (HEAD)")
async def live() -> JSONResponse:
    """Report that the process is running. Never touches the database."""
    return JSONResponse(LiveResponse(status="ok").model_dump(), headers=_NO_STORE)


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses=_READY_RESPONSES,
    summary="Readiness probe",
)
@router.head(
    "/ready",
    response_model=ReadyResponse,
    responses=_READY_RESPONSES,
    summary="Readiness probe (HEAD)",
)
async def ready(request: Request, settings: SettingsDep) -> JSONResponse:
    """Report whether the database answers ``SELECT 1`` within the readiness timeout."""
    engine = cast(AsyncEngine, request.app.state.engine)
    try:
        async with asyncio.timeout(settings.READINESS_TIMEOUT_SECONDS):
            await check_database(engine)
    except Exception as exc:  # any failure means "not ready"
        logger.warning(
            "readiness check failed",
            extra={"error_type": type(exc).__name__},
        )
        return JSONResponse(
            NotReadyResponse(status="not_ready").model_dump(), status_code=503, headers=_NO_STORE
        )
    return JSONResponse(ReadyResponse(status="ready").model_dump(), headers=_NO_STORE)
