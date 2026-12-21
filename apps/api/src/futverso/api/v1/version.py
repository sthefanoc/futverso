"""Service version endpoint."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from futverso import __version__
from futverso.api.deps import SettingsDep

SERVICE_NAME: Literal["futverso-api"] = "futverso-api"

router = APIRouter(tags=["meta"])


class VersionResponse(BaseModel):
    service: Literal["futverso-api"]
    version: str
    commit: str


@router.get("/version", response_model=VersionResponse, summary="Service version")
async def get_version(settings: SettingsDep) -> VersionResponse:
    """Return the service name, package version and deployed git commit."""
    return VersionResponse(service=SERVICE_NAME, version=__version__, commit=settings.commit_sha)
