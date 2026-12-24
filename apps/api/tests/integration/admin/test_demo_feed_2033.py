"""The packaged 2033 feed, from seed to ``source_refs``, through the admin CLI only (ADR-025).

The seed leaves 2033 structure only; the feed's ten fixtures are synced, mapped (season,
stage and round; the clubs come from the seed), reconciled, approved and then served with
``source_refs`` pointing at the synthetic ``futverso-demo`` source. Fictional data only.
"""

import io
import json
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from futverso.cli import admin
from futverso.core.config import Settings
from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client

FEED = "futverso-demo-feed-2033.csv"
SEASON = "liga-ficticia-demo/2033"
STAGE = "pontos-corridos"
KEY = f"{SEASON}/{STAGE}"
SCOPE = ["--source", "futverso-demo", "--season-ref", "2033"]
ACTOR = ["--actor", "cli:ops"]
MAPPINGS = [
    ["map-season", "--external-id", SEASON, "--season", SEASON],
    ["map-stage", "--external-id", KEY, "--season", SEASON, "--stage", STAGE],
    ["map-round", "--external-id", f"{KEY}/r01", "--season", SEASON, "--stage", STAGE,
     "--round", "1"],
]  # fmt: skip


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


async def test_the_2033_feed_is_approved_and_served_with_its_refs(
    migrated_database_url: str, migrated_conninfo: str, client: AsyncClient
) -> None:
    del migrated_conninfo  # requested for its truncate-after-test teardown
    # INGEST_FILES_DIR unset: the packaged feed directory.
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(migrated_database_url))

    async def cli(*argv: str) -> dict[str, Any]:
        out = io.StringIO()
        code = await admin.run(
            admin.parse_args(argv), stdout=out, settings_factory=lambda: settings
        )
        body = json.loads(out.getvalue())
        assert code == 0, body
        return body

    assert len((await cli("seed-demo"))["result"]["releases"]) == 12
    synced = (await cli("ingest", "sync", FEED, *SCOPE, *ACTOR))["result"]
    assert (synced["run"]["status"], synced["run"]["records_staged"]) == ("succeeded", 10)
    assert synced["reconciliation"]["outcomes"]["unresolved"] == 10
    for mapping in MAPPINGS:
        mapped = await cli(
            mapping[0], "--source", "futverso-demo", *mapping[1:], "--confirm", *ACTOR
        )
        assert mapped["result"]["status"] == "confirmed"
    reconciled = await cli("ingest", "reconcile", *SCOPE, *ACTOR)
    assert reconciled["result"]["reconciliation"]["outcomes"]["new"] == 10

    plan = (await cli("ingest", "approve", *SCOPE, *ACTOR, "--dry-run"))["result"]["plan"]
    assert plan["new"] == 10
    approved = await cli("ingest", "approve", *SCOPE, *ACTOR, "--expect-plan", plan["checksum"])
    result = approved["result"]
    assert result["release"] == {
        "dataset_version": 13,
        "revisions_written": 10,
        "matches_created": 10,
    }
    assert (result["mappings_confirmed"], result["records_published"]) == (10, 10)
    assert [season["structure_issues"] for season in result["seasons"]] == [[]]
    season_id = result["seasons"][0]["season_id"]

    page = (
        await client.get("/api/v1/matches", params={"season_id": season_id, "limit": 100})
    ).json()
    assert page["meta"]["dataset_version"] == 13
    assert len(page["items"]) == 10
    for item in page["items"]:
        assert item["revision"]["version"] == 1
        [ref] = item["source_refs"]
        assert ref["source"] == "futverso-demo"
        assert re.fullmatch(r"demo-feed-2033-r01-m(0[1-9]|10)", ref["external_id"])
        assert ref["version"] == 1

    # A seeded match came from no source record: no refs.
    [seeded] = (await client.get("/api/v1/matches", params={"limit": 1})).json()["items"]
    assert seeded["season_id"] != season_id
    assert seeded["source_refs"] == []
    again = (await cli("ingest", "approve", *SCOPE, *ACTOR))["result"]
    assert again["no_op"] is True
