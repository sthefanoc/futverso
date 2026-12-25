"""The ``source`` commands of the admin CLI (task 03.8a, ADR-030) against PostgreSQL.

The ADR-029 takedown procedure runs end to end on the synthetic demo source only:
review rejected, purge raw and staged payloads, take down; then nothing of it is
displayed and no payload of it remains. Fictional data only.
"""

import io
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli import admin
from futverso.core.config import Settings
from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client

SEASON = ["--season", "liga-ficticia-demo/2031"]
ACTOR = ["--actor", "cli:ops"]
DEMO = ["--source", "futverso-demo"]
REVIEW = ["--note", "Revisão fictícia", "--reviewed-on", "2026-12-25"]
PAYLOADS = """
SELECT (SELECT count(*) FROM source_record r JOIN source s ON s.id = r.source_id
        WHERE s.slug = 'futverso-demo' AND r.payload IS NOT NULL),
       (SELECT count(*) FROM staging_record r JOIN source s ON s.id = r.source_id
        WHERE s.slug = 'futverso-demo' AND r.normalized_payload IS NOT NULL),
       (SELECT count(*) FROM source_takedown)
"""


@pytest.fixture
def cli(migrated_database_url: str, migrated_conninfo: str) -> Any:
    del migrated_conninfo  # requested for its truncate-after-test teardown
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(migrated_database_url))

    async def run(*argv: str, code: int = 0) -> dict[str, Any]:
        out = io.StringIO()
        got = await admin.run(admin.parse_args(argv), stdout=out, settings_factory=lambda: settings)
        body: dict[str, Any] = json.loads(out.getvalue())
        assert got == code, body
        return body

    return run


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


async def _payloads(session: AsyncSession) -> tuple[int, ...]:
    await session.rollback()
    return tuple((await session.execute(text(PAYLOADS))).one())


async def _displayed(client: AsyncClient) -> list[str]:
    return [source["slug"] for source in (await client.get("/api/v1/sources")).json()["items"]]


async def test_register_review_and_show(cli: Any) -> None:
    source = ["--source", "fonte-real-ficticia"]
    registered = await cli(
        "source", "register", "--slug", "fonte-real-ficticia", "--name", "Fonte fictícia",
        "--kind", "dataset", "--homepage-url", "https://fonte.example/", *ACTOR,
    )  # fmt: skip
    result = registered["result"]
    assert (result["licence_status"], result["is_synthetic"], result["uses"]) == (
        "pending", False, []
    )  # fmt: skip
    failed = await cli("source", "review", *source, "--status", "approved", "--uses", "all",
                       *REVIEW, *ACTOR, code=1)  # fmt: skip
    assert failed["error"]["code"] == "PROVENANCE_VALIDATION_ERROR"  # no terms URL yet
    reviewed = await cli(
        "source", "review", *source, "--status", "approved", "--uses", "storage,display",
        "--terms-url", "https://fonte.example/termos", *REVIEW, *ACTOR,
    )  # fmt: skip
    assert reviewed["result"]["uses"] == ["storage", "display"]
    assert "Revisão fictícia" not in json.dumps(reviewed)  # the note is not echoed
    shown = (await cli("source", "show", *source))["result"]
    assert (shown["licence_status"], shown["reviewed_by"], shown["reviewed_on"]) == (
        "approved", "cli:ops", "2026-12-25"
    )  # fmt: skip
    assert (shown["licence_note"], shown["withholds"]) == ("Revisão fictícia", [])
    for command, code in (
        (["source", "show", "--source", "fonte-inexistente"], "UNKNOWN_SOURCE"),
        (["source", "register", "--slug", "fonte-real-ficticia", "--name", "Outra",
          "--kind", "api", *ACTOR], "SLUG_CONFLICT"),
        (["source", "takedown", *source, "--season", "liga-inexistente/2031",
          "--reason", "x", *ACTOR], "UNKNOWN_COMPETITION"),
        (["source", "reinstate", *source, "--reason", "x", *ACTOR], "TAKEDOWN_NOT_ACTIVE"),
    ):  # fmt: skip
        assert (await cli(*command, code=1))["error"]["code"] == code


async def test_the_takedown_procedure_on_the_demo_source(
    cli: Any, client: AsyncClient, session: AsyncSession
) -> None:
    await cli("seed-demo")
    await cli("ingest", "sync", "futverso-demo-feed-2033.csv", *DEMO, "--season-ref", "2033",
              *ACTOR)  # fmt: skip
    checksum = (await cli("coverage", "show", *SEASON))["result"]["report_checksum"]
    await cli("coverage", "certify", *SEASON, "--expect-report", checksum, "--note", "Ok",
              *ACTOR)  # fmt: skip
    before = await _payloads(session)
    assert before[0] > 0
    assert before[1:] == (10, 0)
    now = datetime.now(UTC).isoformat()
    takedown = ["source", "takedown", *DEMO, "--reason", "Pedido fictício", *ACTOR]

    dry = await cli("source", "purge", *DEMO, "--before", now, *ACTOR, "--dry-run")
    assert (dry["result"]["raw_purged"], dry["result"]["staged_purged"]) == before[:2]
    assert (await cli(*takedown, "--dry-run"))["dry_run"] is True
    assert await _payloads(session) == before  # a dry run keeps nothing

    assert await _displayed(client) == ["futverso-demo"]

    # ADR-029 steps: reject, purge, take down.
    await cli("source", "review", *DEMO, "--status", "rejected", *REVIEW, *ACTOR)
    purged = (await cli("source", "purge", *DEMO, "--before", now, "--raw", "--staged",
                        *ACTOR))["result"]  # fmt: skip
    assert (purged["raw_purged"], purged["staged_purged"]) == before[:2]
    assert (await cli(*takedown))["result"]["action"] == "withhold"
    assert await _payloads(session) == (0, 0, 1)

    assert await _displayed(client) == []
    matches = (await client.get("/api/v1/matches", params={"limit": 100})).json()["items"]
    assert {(m["result_state"], m["status"], m["score"]) for m in matches} == {
        ("withdrawn", None, None)
    }  # fmt: skip
    assert (await client.get("/api/v1/matches?status=finished")).json()["items"] == []
    report = (await cli("coverage", "show", *SEASON))["result"]
    assert "RESULTS_WITHHELD" in [reason["code"] for reason in report["reasons"]]
    assert report["certification"]["state"] == "lapsed"
    assert report["features"]["scores"]["observed_count"] == 0
    shown = (await cli("source", "show", *DEMO))["result"]
    assert [w["season_id"] for w in shown["withholds"]] == [None]

    await cli("source", "reinstate", *DEMO, "--reason", "Pedido retirado", *ACTOR)
    matches = (await client.get("/api/v1/matches", params={"limit": 100})).json()["items"]
    assert {m["result_state"] for m in matches} == {"available"}
