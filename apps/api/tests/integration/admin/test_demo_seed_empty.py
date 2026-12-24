"""The demo seed on an empty database: the dry run and the source refusal."""

import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from futverso.cli import admin
from futverso.modules.provenance.models import SourceKind
from futverso.modules.provenance.service import register_source
from tests.integration.admin.test_demo_seed import EMPTY, cli, counts


def test_dry_run_keeps_nothing(migrated_database_url: str, migrated_conninfo: str) -> None:
    code, body = cli(migrated_database_url, "seed-demo", "--dry-run")
    assert code == 0, body
    assert body["dry_run"] is True
    assert len(body["result"]["releases"]) == 12
    assert counts(migrated_conninfo) == EMPTY


async def test_a_non_synthetic_demo_source_is_refused(
    migrated_database_url: str, migrated_conninfo: str
) -> None:
    engine = create_async_engine(migrated_database_url, hide_parameters=True)
    try:
        async with admin.admin_session(engine, dry_run=False) as session:
            await register_source(
                session, slug="futverso-demo", name="Not synthetic", kind=SourceKind.DATASET
            )
    finally:
        await engine.dispose()
    code, body = await asyncio.to_thread(cli, migrated_database_url, "seed-demo")
    assert code == 3
    assert body["error"]["code"] == "SEED_REFUSED"
    assert counts(migrated_conninfo) == EMPTY
