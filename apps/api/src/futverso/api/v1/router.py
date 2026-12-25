"""Versioned API router. Feature modules include their routers here."""

from fastapi import APIRouter

from futverso.api.v1 import version
from futverso.core.errors import PROBLEM_RESPONSES
from futverso.modules.catalog import router as catalog
from futverso.modules.coverage import router as coverage
from futverso.modules.matches import router as matches
from futverso.modules.provenance import router as provenance

api_v1_router = APIRouter(prefix="/api/v1", responses=PROBLEM_RESPONSES)
api_v1_router.include_router(version.router)
api_v1_router.include_router(catalog.router)
api_v1_router.include_router(matches.router)
api_v1_router.include_router(coverage.router)
api_v1_router.include_router(provenance.router)
