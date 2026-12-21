"""Versioned API router. Feature modules include their routers here."""

from fastapi import APIRouter

from futverso.api.v1 import version
from futverso.core.errors import PROBLEM_RESPONSES

api_v1_router = APIRouter(prefix="/api/v1", responses=PROBLEM_RESPONSES)
api_v1_router.include_router(version.router)
