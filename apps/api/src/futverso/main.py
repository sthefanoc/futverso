"""Application factory."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from futverso import __version__
from futverso.api import health
from futverso.api.v1.router import api_v1_router
from futverso.core.config import Settings, get_settings
from futverso.core.db import create_engine_from_settings, create_sessionmaker
from futverso.core.errors import (
    UnhandledExceptionMiddleware,
    install_exception_handlers,
    install_problem_openapi,
)
from futverso.core.logging import configure_logging
from futverso.core.request_id import REQUEST_ID_HEADER, RequestContextMiddleware

logger = logging.getLogger("futverso")

API_TITLE = "Futverso API"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Create the database engine on startup and dispose of it on shutdown.

    The schema is never created here: migrations are applied explicitly with Alembic.
    """
    settings: Settings = app.state.settings
    engine = create_engine_from_settings(settings)
    app.state.engine = engine
    app.state.sessionmaker = create_sessionmaker(engine)
    logger.info("application started")
    try:
        yield
    finally:
        await engine.dispose()
        logger.info("application stopped")


def create_app(settings: Settings | None = None, *, configure_logs: bool = True) -> FastAPI:
    """Build the FastAPI application.

    ``settings`` defaults to values loaded from the environment. ``configure_logs`` lets
    tooling (such as the OpenAPI exporter) build the app without touching global logging.
    """
    settings = settings or get_settings()
    if configure_logs:
        configure_logging(settings.log_level_number)

    app = FastAPI(
        title=API_TITLE,
        version=__version__,
        openapi_url="/openapi.json",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = settings

    install_exception_handlers(app)

    # Middleware order: the last added is the outermost. UnhandledExceptionMiddleware is
    # added first (innermost) so CORS and RequestContextMiddleware wrap its 500 responses.
    app.add_middleware(UnhandledExceptionMiddleware)
    if settings.ALLOWED_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.ALLOWED_ORIGINS,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "Accept", REQUEST_ID_HEADER],
            expose_headers=[REQUEST_ID_HEADER],
        )
    # Added last so it wraps CORS: preflight responses also carry X-Request-ID.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    app.include_router(api_v1_router)
    install_problem_openapi(app)
    return app
