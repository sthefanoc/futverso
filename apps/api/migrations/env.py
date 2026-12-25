"""Async Alembic environment for the Futverso API.

The URL comes from ``MIGRATION_DATABASE_URL`` (falling back to ``DATABASE_URL``) in the
process environment. Callers such as tests may instead set
``config.attributes["database_url"]``. The URL is never written to logs.
"""

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# Importing a module's models registers its tables on Base.metadata (autogenerate and
# ``alembic check``). Add every new domain module here.
import futverso.core.events  # pyright: ignore[reportUnusedImport]
import futverso.core.jobs  # pyright: ignore[reportUnusedImport]
import futverso.modules.catalog.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.coverage.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.ingestion.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.matches.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.provenance.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.config import normalize_database_url
from futverso.core.db import Base

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def get_database_url() -> str:
    """Return the migration database URL, normalized to the psycopg driver."""
    explicit = config.attributes.get("database_url")
    raw = explicit or os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not raw:
        msg = "Set MIGRATION_DATABASE_URL or DATABASE_URL to run migrations."
        raise RuntimeError(msg)
    return normalize_database_url(str(raw))


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting (``alembic upgrade --sql``)."""
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations on an async engine created only for this command."""
    connectable = async_engine_from_config(
        {"sqlalchemy.url": get_database_url()},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        hide_parameters=True,
    )
    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
