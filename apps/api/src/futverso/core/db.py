"""Database engine, declarative base and request-scoped async sessions."""

import math
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from futverso.core.config import Settings

# ``column_0_N_*`` spells every column of a multi-column constraint or index, so two
# unique constraints that start with the same column (``competition_id``) never collide.
# Names longer than 63 characters are truncated deterministically by SQLAlchemy.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for all ORM models (domain modules under ``futverso.modules``)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    """``created_at`` and ``updated_at`` (timestamptz, set by the database).

    ``eager_defaults`` fetches both values with ``RETURNING`` on insert and update, so they
    never trigger an implicit (async-incompatible) lazy load after a commit.
    """

    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# libpq (and psycopg's async connect) treat any connect_timeout below 2 seconds as 2.
_MIN_CONNECT_TIMEOUT_SECONDS = 2


def connect_timeout_seconds(settings: Settings) -> int:
    """libpq ``connect_timeout``: the readiness timeout rounded up, at least 2 seconds.

    The readiness probe is additionally bounded by ``asyncio.timeout``, so a short
    ``READINESS_TIMEOUT_SECONDS`` still caps probe latency below this value.
    """
    return max(_MIN_CONNECT_TIMEOUT_SECONDS, math.ceil(settings.READINESS_TIMEOUT_SECONDS))


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Create the application's async engine. No connection is opened here."""
    return create_async_engine(
        settings.DATABASE_URL.get_secret_value(),
        pool_pre_ping=True,
        # Keep bound parameters (user input, possibly personal data) out of exception
        # messages and therefore out of logged tracebacks.
        hide_parameters=True,
        connect_args={"connect_timeout": connect_timeout_seconds(settings)},
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create the session factory bound to ``engine``."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield one session per request.

    The dependency never commits: the service layer owns transaction boundaries. Any
    exception raised while the session is in use triggers a rollback, and the session is
    always closed so that its connection returns to the pool.
    """
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.sessionmaker)
    session = factory()
    try:
        yield session
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


# scope="function": teardown runs right after the endpoint returns, before the response is
# sent, so the connection goes back to the pool as early as possible.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]
