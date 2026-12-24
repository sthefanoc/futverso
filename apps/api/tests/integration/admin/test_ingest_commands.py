"""Ingestion and mapping commands of the admin CLI against PostgreSQL (fictional data only).

The demo flow uses only CLI entry points: sync, report, ``map-*``, reconcile, report,
approve (dry run, then pinned to the previewed plan).
"""

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli import admin
from futverso.core.config import Settings
from tests.integration.ingestion.builders import (
    COMPETITION_REF,
    FIXTURES,
    LEAGUE,
    SLUG,
    STAGE_REF,
    counts,
    feed_source,
    make_world,
    map_refs,
    reconcile,
)

SEASON = f"{COMPETITION_REF}/2033"
SCOPE = ["--source", SLUG, "--season-ref", "2033"]
ACTOR = ["--actor", "cli:ops"]


def _cli(database_url: str, root: Path) -> Any:
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(database_url), INGEST_FILES_DIR=root)

    async def run(*argv: str) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        code = await admin.run(
            admin.parse_args(argv), stdout=out, settings_factory=lambda: settings
        )
        return code, json.loads(out.getvalue())

    return run


@pytest.fixture
def cli(migrated_database_url: str) -> Any:
    return _cli(migrated_database_url, FIXTURES)


def _target(entity: str, key: str) -> list[str]:
    """The canonical side of each fictional feed key (see ``make_world``)."""
    last = key.rsplit("/", 1)[-1]
    match entity:
        case "season":
            return ["--season", SEASON]
        case "stage":
            return ["--season", SEASON, "--stage", STAGE_REF]
        case "round":
            return ["--season", SEASON, "--stage", STAGE_REF, "--round", str(int(last[1:]))]
        case "club":
            return ["--club", f"clube-ingestao-{last[-2:]}"]
        case _:
            return ["--venue", f"estadio-ingestao-{last[-2:]}"]


async def test_the_demo_flow_uses_only_the_cli(cli: Any, session: AsyncSession) -> None:
    await feed_source(session)
    await make_world(session)
    code, synced = await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR)
    assert code == 0
    run, reconciled = synced["result"]["run"], synced["result"]["reconciliation"]
    assert (run["status"], run["records_staged"]) == ("succeeded", 30)
    assert reconciled["outcomes"]["unresolved"] == 30
    code, report = await cli("ingest", "report", *SCOPE)
    assert code == 0
    issues = report["result"]["issues"]
    assert issues["open_by_code"] == {"UNRESOLVED_REFERENCES": 30}
    keys = issues["unmapped_keys"]
    assert len(keys) == 24  # 1 season, 1 stage, 10 rounds, 6 clubs, 6 venues
    for row in keys:
        code, mapped = await cli(
            f"map-{row['entity']}", "--source", SLUG, "--external-id", row["key"],
            *_target(row["entity"], row["key"]), "--confirm", *ACTOR,
        )  # fmt: skip
        assert (code, mapped["result"]["status"]) == (0, "confirmed"), mapped
    code, again = await cli("ingest", "reconcile", *SCOPE, *ACTOR)
    assert code == 0
    assert again["result"]["reconciliation"]["outcomes"]["new"] == 30
    assert again["result"]["reconciliation"]["issues_resolved"] == 30
    code, final = await cli("ingest", "report", *SCOPE)
    assert final["result"]["reconciliation"] == {"new": 30}
    assert final["result"]["staging"] == {"reconciled": 30}
    assert final["result"]["issues"]["open_total"] == 0
    assert final["result"]["run"]["records_staged"] == 30
    code, resynced = await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR)
    assert resynced["result"]["run"]["records_unchanged"] == 30
    assert resynced["result"]["reconciliation"]["outcomes"]["new"] == 30

    code, preview = await cli("ingest", "approve", *SCOPE, *ACTOR, "--dry-run", "--limit", "2")
    plan = preview["result"]["plan"]
    assert (code, preview["dry_run"], plan["new"], len(plan["records"])) == (0, True, 30, 2)
    assert re.fullmatch(r"[0-9a-f]{64}", plan["checksum"])
    pinned = ["--expect-plan", plan["checksum"]]
    code, approved = await cli("ingest", "approve", *SCOPE, *ACTOR, *pinned)
    result = approved["result"]
    assert (code, result["plan"]["checksum"], result["no_op"]) == (0, plan["checksum"], False)
    assert result["release"] == {
        "dataset_version": 1,
        "revisions_written": 30,
        "matches_created": 30,
    }
    assert (result["mappings_confirmed"], result["records_published"]) == (30, 30)
    assert [s["structure_issues"] for s in result["seasons"]] == [[]]
    code, final = await cli("ingest", "report", *SCOPE)
    assert final["result"]["staging"] == {"published": 30}
    code, stale = await cli("ingest", "approve", *SCOPE, *ACTOR, *pinned)  # already published
    assert (code, stale["error"]["code"]) == (1, "PLAN_STALE")


ROW_COUNTS = text(
    "SELECT tablename, (xpath('/row/c/text()', query_to_xml("
    "format('SELECT count(*) AS c FROM %I', tablename), false, true, '')))[1]::text::int"
    " FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
)


async def _row_counts(session: AsyncSession) -> dict[str, int]:
    """Every application table's row count (the dry-run contract)."""
    await session.rollback()
    return {name: count for name, count in await session.execute(ROW_COUNTS)}


async def test_a_dry_run_approval_keeps_nothing(cli: Any, session: AsyncSession) -> None:
    await feed_source(session)
    world = await make_world(session)
    code, _ = await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR)
    source = await session.scalar(text("SELECT id FROM source"))
    await map_refs(session, source, world.keys())
    await reconcile(session, source)
    before = await _row_counts(session)
    assert (len(before) > 20, before["staging_record"]) == (True, 30)
    code, body = await cli("ingest", "approve", *SCOPE, *ACTOR, "--dry-run")
    assert (code, body["dry_run"], body["result"]["records_published"]) == (0, True, 30)
    assert body["result"]["release"]["dataset_version"] == 1
    assert await _row_counts(session) == before  # no table changed, no outbox event

    code, body = await cli("ingest", "approve", *SCOPE, *ACTOR, "--run-id", str(source))
    assert (code, body["error"]["code"]) == (1, "RUN_NOT_IN_SCOPE")
    code, body = await cli("ingest", "approve", "--source", "fonte-nenhuma", "--season-ref",
                           "2033", *ACTOR)  # fmt: skip
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_SOURCE")
    with pytest.raises(SystemExit) as usage:
        admin.parse_args(["ingest", "approve", *SCOPE, *ACTOR, "--expect-plan", "abc"])
    assert usage.value.code == 2


async def test_a_dry_run_sync_keeps_nothing(cli: Any, session: AsyncSession) -> None:
    await feed_source(session)
    before = await counts(session)
    code, body = await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR, "--dry-run")
    assert (code, body["dry_run"]) == (0, True)
    assert body["result"]["run"]["records_staged"] == 30
    assert body["result"]["reconciliation"]["outcomes"]["unresolved"] == 30
    assert await counts(session) == before
    code, report = await cli("ingest", "report", *SCOPE)
    assert (code, report["result"]["run"], report["result"]["issues"]["open_total"]) == (0, None, 0)


def _long_feed(path: Path, rows: int) -> None:
    """``rows`` fictional scheduled matches (more than one 200-row page)."""
    with LEAGUE.open(encoding="utf-8") as handle:
        template = next(csv.DictReader(handle))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(template))
        writer.writeheader()
        for n in range(rows):
            writer.writerow({
                **template, "external_id": f"ext-match-long-{n:04d}", "status": "NS",
                "home_goals": "", "away_goals": "",
            })  # fmt: skip


async def test_a_page_limit_resumes_and_a_changed_file_fails(
    migrated_database_url: str, session: AsyncSession, tmp_path: Path
) -> None:
    cli = _cli(migrated_database_url, tmp_path)
    await feed_source(session)
    feed = tmp_path / "long.csv"
    _long_feed(feed, 250)
    code, first = await cli("ingest", "sync", "long.csv", *SCOPE, *ACTOR, "--max-pages", "1")
    assert code == 0
    run = first["result"]["run"]
    assert (run["status"], run["error_code"], run["records_staged"]) == (
        "failed",
        "PAGE_LIMIT_REACHED",
        200,
    )
    assert (run["has_cursor"], first["result"]["reconciliation"]) == (True, None)
    resume = ["--resume-run-id", run["run_id"]]
    _long_feed(feed, 251)  # the file changed: its cursor no longer applies
    code, failed = await cli("ingest", "sync", "long.csv", *SCOPE, *ACTOR, *resume)
    assert code == 1
    assert (failed["error"]["code"], failed["provider_code"]) == ("SOURCE_ERROR", "INVALID_CURSOR")
    assert (failed["run"]["run_id"], failed["run"]["has_cursor"]) == (run["run_id"], True)
    _long_feed(feed, 250)
    code, resumed = await cli("ingest", "sync", "long.csv", *SCOPE, *ACTOR, *resume)
    assert code == 0
    assert resumed["result"]["run"]["status"] == "succeeded"
    assert resumed["result"]["run"]["records_staged"] == 250
    assert resumed["result"]["reconciliation"]["outcomes"]["unresolved"] == 250


async def test_issues_are_listed_resolved_once_and_filtered(
    cli: Any, session: AsyncSession
) -> None:
    await feed_source(session)
    await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR)
    code, report = await cli("ingest", "report", *SCOPE, "--limit", "2")
    listed = report["result"]["issues"]["listed"]
    assert (code, len(listed), report["result"]["issues"]["open_total"]) == (0, 2, 30)
    issue = listed[0]
    assert issue["code"] == "UNRESOLVED_REFERENCES"
    resolve = ["ingest", "resolve-issue", issue["id"], "--resolution", "ignored", *ACTOR]
    code, dry = await cli(*resolve, "--note", "Known gap", "--dry-run")
    assert (code, dry["result"]["resolution"]) == (0, "ignored")
    code, done = await cli(*resolve, "--note", "Known gap")
    assert (code, done["result"]["resolution"]) == (0, "ignored")
    code, twice = await cli(*resolve, "--note", "Again")
    assert (code, twice["error"]["code"]) == (1, "ISSUE_ALREADY_RESOLVED")
    code, blank = await cli("ingest", "resolve-issue", listed[1]["id"], "--resolution",
                            "resolved", "--note", " ", *ACTOR)  # fmt: skip
    assert (code, blank["error"]["code"]) == (1, "INGESTION_VALIDATION_ERROR")
    code, missing = await cli(
        "ingest", "resolve-issue", "00000000-0000-0000-0000-000000000001", "--resolution",
        "resolved", "--note", "n", *ACTOR,
    )  # fmt: skip
    assert (code, missing["error"]["code"]) == (1, "ISSUE_NOT_FOUND")
    code, filtered = await cli("ingest", "report", *SCOPE, "--code", "STATUS_CONFLICT")
    assert (code, filtered["result"]["issues"]["listed"]) == (0, [])
    code, too_many = await cli("ingest", "report", *SCOPE, "--limit", "501")
    assert (code, too_many["error"]["code"]) == (1, "INVALID_LIMIT")


async def test_mappings_are_idempotent_reviewed_and_checked(
    cli: Any, session: AsyncSession
) -> None:
    await feed_source(session)
    await make_world(session)
    club = ["map-club", "--source", SLUG, "--external-id", "ext-club-01", *ACTOR]
    code, proposed = await cli(*club, "--club", "clube-ingestao-01")
    assert (code, proposed["result"]["status"], proposed["result"]["created"]) == (
        0,
        "proposed",
        True,
    )
    code, again = await cli(*club, "--club", "clube-ingestao-01")
    assert (again["result"]["mapping_id"], again["result"]["created"]) == (
        proposed["result"]["mapping_id"],
        False,
    )
    code, conflict = await cli(*club, "--club", "clube-ingestao-02")
    assert (code, conflict["error"]["code"]) == (1, "MAPPING_CONFLICT")
    review = ["review-mapping", proposed["result"]["mapping_id"], *ACTOR]
    code, confirmed = await cli(*review, "--decision", "confirm", "--note", "Same crest")
    assert (code, confirmed["result"]["status"]) == (0, "confirmed")
    code, invalid = await cli(*review, "--decision", "reject")
    assert (code, invalid["error"]["code"]) == (1, "INVALID_MAPPING_TRANSITION")
    code, rejected = await cli(
        "map-venue", "--source", SLUG, "--external-id", "estadio-x", "--venue",
        "estadio-ingestao-01", *ACTOR,
    )  # fmt: skip
    code, body = await cli(
        "review-mapping", rejected["result"]["mapping_id"], "--decision", "reject", *ACTOR
    )
    assert (code, body["result"]["status"]) == (0, "rejected")
    base = ["--source", SLUG, "--external-id", "k", *ACTOR]
    for argv, error in [
        (["map-season", *base, "--season", f"{COMPETITION_REF}/1999"], "UNKNOWN_SEASON"),
        (["map-season", *base, "--season", "nope/2033"], "UNKNOWN_COMPETITION"),
        (["map-stage", *base, "--season", SEASON, "--stage", "nope"], "UNKNOWN_STAGE"),
        (["map-round", *base, "--season", SEASON, "--stage", STAGE_REF, "--round", "99"],
         "UNKNOWN_ROUND"),
        (["map-venue", *base, "--venue", "nope"], "UNKNOWN_VENUE"),
        (["map-match", *base, "--match-id", "00000000-0000-0000-0000-000000000001"],
         "UNKNOWN_REFERENCE"),
        (["map-club", "--source", "nope", "--external-id", "k", "--club", "x", *ACTOR],
         "UNKNOWN_SOURCE"),
    ]:  # fmt: skip
        code, body = await cli(*argv)
        assert (code, body["error"]["code"]) == (1, error), argv


async def test_sync_refusals(cli: Any, session: AsyncSession) -> None:
    code, body = await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR)
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_SOURCE")
    await feed_source(session, synthetic=False)
    code, body = await cli("ingest", "sync", LEAGUE.name, *SCOPE, *ACTOR)
    assert (code, body["error"]["code"]) == (1, "SOURCE_NOT_ENABLED")
    code, body = await cli("ingest", "reconcile", *SCOPE, *ACTOR)
    assert (code, body["result"]["reconciliation"]["records"]) == (0, 0)
