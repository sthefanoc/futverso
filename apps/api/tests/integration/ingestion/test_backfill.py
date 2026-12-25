"""``ingest backfill`` against PostgreSQL (ADR-028), over the fictional feed in process.

The feed app runs behind ``httpx.ASGITransport`` (no socket), swapped in through the
``cli.ingest.http_transport`` seam or given to ``backfill.backfill`` directly. Retry waits
are configured to 0 s and the spacing to 0 s, so nothing sleeps. Lists are compared with
an explicit ORDER BY or in the provider's own (sorted) order.
"""

import asyncio
import io
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import httpx
import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from futverso.cli import admin, ingest
from futverso.core.config import Settings
from futverso.modules.ingestion import backfill, service
from futverso.modules.ingestion.fictional_http import FictionalHttpProvider
from futverso.modules.ingestion.http_client import HttpFetcher, http_policy
from futverso.modules.ingestion.models import IngestionRun, StagingRecord
from futverso.modules.matches.models import DatasetRelease
from futverso.seed.fictional_feed import create_app
from tests.integration.ingestion.builders import SLUG, counts, feed_source

KEY = "fictional-key"
HOST = "feed.futverso.example"
COMPETITION = "liga-ficticia-demo"
DISCOVERY = f"/v1/competitions/{COMPETITION}/seasons"
HTTP = ["ingest", "backfill", "--source", SLUG, "--http", "--actor", "cli:ops"]
ALL = [*HTTP, "--competition-ref", COMPETITION]


class Feed(httpx.AsyncBaseTransport):
    """The fictional feed over ASGI. Records each request's path; the 1-based request
    numbers in ``fail`` get a 503 instead."""

    def __init__(self, fail: Iterable[int] = ()) -> None:
        self.inner = httpx.ASGITransport(app=create_app(app_env="test", api_key=KEY))
        self.paths: list[str] = []
        self.fail = set(fail)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if len(self.paths) in self.fail:
            return httpx.Response(503)
        return await self.inner.handle_async_request(request)


def _settings(database_url: str, key: str = KEY) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL=SecretStr(database_url),
        INGEST_HTTP_BASE_URL=f"http://{HOST}/v1",
        INGEST_HTTP_ALLOWED_HOSTS=[HOST],
        INGEST_HTTP_API_KEY=SecretStr(key),
        INGEST_HTTP_MIN_INTERVAL_SECONDS=0,
        INGEST_HTTP_MAX_RETRY_WAIT_SECONDS=0,  # the jitter is uniform(0, 0): no waiting
    )


type Cli = Callable[..., Awaitable[tuple[int, dict[str, Any]]]]


@pytest.fixture
def feed(monkeypatch: pytest.MonkeyPatch) -> Feed:
    feed = Feed()
    monkeypatch.setattr(ingest, "http_transport", lambda: feed)
    return feed


@pytest.fixture
def cli(migrated_database_url: str) -> Cli:
    settings = _settings(migrated_database_url)

    async def run(*argv: str) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        code = await admin.run(
            admin.parse_args(argv), stdout=out, settings_factory=lambda: settings
        )
        return code, json.loads(out.getvalue())

    return run


def _seasons(body: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (s["season_ref"], s["action"])
        + (() if s["run"] is None else (s["run"]["records_staged"], s["run"]["records_unchanged"]))
        for s in body["seasons"]
    ]


async def test_discovery_syncs_each_season_then_resyncs_or_skips(
    cli: Cli, feed: Feed, session: AsyncSession
) -> None:
    await feed_source(session)
    code, body = await cli(*ALL)
    result = body["result"]
    assert code == 0
    assert _seasons(result) == [("2032", "synced", 6, 0), ("2033", "synced", 10, 0)]
    assert [s["reconciliation"]["outcomes"]["unresolved"] for s in result["seasons"]] == [6, 10]
    assert (result["provider"], result["source"], result["competition_ref"]) == (
        "http", SLUG, COMPETITION,
    )  # fmt: skip
    assert (result["remaining"], result["complete"], result["requests"]) == ([], True, 3)
    assert feed.paths == [DISCOVERY, "/v1/seasons/2032/matches", "/v1/seasons/2033/matches"]

    code, again = await cli(*ALL)  # idempotent: the checksums match
    assert _seasons(again["result"]) == [("2032", "synced", 0, 6), ("2033", "synced", 0, 10)]

    del feed.paths[:]
    code, resumed = await cli(*ALL, "--resume")  # both done: only the discovery request
    assert _seasons(resumed["result"]) == [("2032", "skipped"), ("2033", "skipped")]
    assert (code, resumed["result"]["requests"], feed.paths) == (0, 1, [DISCOVERY])

    await session.rollback()
    creators = await session.scalars(select(IngestionRun.created_by).distinct())
    assert set(creators) == {"cli:ops"}
    assert await session.scalar(select(func.count()).select_from(StagingRecord)) == 16
    assert await session.scalar(select(func.count()).select_from(DatasetRelease)) == 0


async def test_a_csv_sync_then_an_http_backfill_stages_nothing(
    cli: Cli, feed: Feed, session: AsyncSession
) -> None:
    await feed_source(session)
    scope = ["--source", SLUG, "--season-ref", "2032", "--actor", "cli:ops"]
    code, synced = await cli("ingest", "sync", "futverso-demo-feed-2032.csv", *scope)
    assert (code, synced["result"]["run"]["records_staged"]) == (0, 6)
    code, body = await cli(*HTTP, "--season-ref", "2032")
    assert (code, _seasons(body["result"])) == (0, [("2032", "synced", 0, 6)])
    assert feed.paths == ["/v1/seasons/2032/matches"]  # explicit refs: no discovery

    csv = ["ingest", "backfill", "--source", SLUG, "--file", "futverso-demo-feed-2033.csv"]
    code, body = await cli(*csv, "--season-ref", "2033", "--actor", "cli:ops")
    assert (code, _seasons(body["result"])) == (0, [("2033", "synced", 10, 0)])
    assert (body["result"]["provider"], body["result"]["requests"]) == ("csv", None)


async def test_page_by_page_resume_continues_the_same_run(session: AsyncSession) -> None:
    source = await feed_source(session)
    settings = _settings("postgresql+psycopg://db.invalid/unused")
    provider = FictionalHttpProvider(
        HttpFetcher(http_policy(settings), transport=Feed()), source_slug=SLUG, page_size=4
    )
    run_ids: set[str] = set()
    async with provider:
        for resume in (False, True):  # pages 1 and 2 of 3: page limit, then resumed
            with pytest.raises(backfill.BackfillFailedError) as caught:
                await backfill.backfill(
                    session, provider=provider, source_id=source.id, actor="cli:ops",
                    season_refs=["2033"], resume=resume, max_pages=1,
                )  # fmt: skip
            error, report = caught.value.error, caught.value.report
            assert (error.code, caught.value.failed_season, report.remaining) == (
                "PAGE_LIMIT_REACHED", "2033", ["2033"],
            )  # fmt: skip
            season = report.seasons[0]
            assert season.action == ("resumed" if resume else "synced")
            assert season.result is not None
            assert (season.result.run.status, season.result.run.has_cursor) == ("failed", True)
            assert season.result.reconciliation is None
            run_ids.add(str(season.result.run.run_id))
        report = await backfill.backfill(
            session, provider=provider, source_id=source.id, actor="cli:ops",
            season_refs=["2033"], resume=True, max_pages=1,
        )  # fmt: skip
    final = report.seasons[0].result
    assert final is not None
    assert (final.run.status, final.run.pages_done, final.run.records_staged) == (
        "succeeded", 3, 10,
    )  # fmt: skip
    run_ids.add(str(final.run.run_id))
    assert (len(run_ids), report.complete, report.requests) == (1, True, 3)
    assert await counts(session) == {"runs": 1, "staged": 10, "issues": 10, "records": 10}


async def test_a_transient_failure_stops_the_backfill_and_resumes(
    cli: Cli, feed: Feed, session: AsyncSession
) -> None:
    await feed_source(session)
    feed.fail = {2, 3, 4}  # every attempt at the first season's page
    code, body = await cli(*ALL)
    assert (code, body["error"]["code"], body["provider_code"]) == (
        1, "SOURCE_ERROR", "SOURCE_UNAVAILABLE",
    )  # fmt: skip
    assert (body["retryable"], body["retry_after_s"], body["failed_season"]) == (True, None, "2032")
    assert (body["seasons"], body["remaining"], body["complete"]) == ([], ["2032", "2033"], False)
    assert (body["requests"], body["run"]["status"], body["run"]["error_code"]) == (
        4, "failed", "SOURCE_UNAVAILABLE",
    )  # fmt: skip
    feed.fail = set()
    code, resumed = await cli(*ALL, "--resume")
    assert code == 0
    assert _seasons(resumed["result"]) == [("2032", "resumed", 6, 0), ("2033", "synced", 10, 0)]
    assert resumed["result"]["seasons"][0]["run"]["run_id"] == body["run"]["run_id"]


async def test_a_dry_run_keeps_nothing(cli: Cli, feed: Feed, session: AsyncSession) -> None:
    await feed_source(session)
    before = await counts(session)
    code, body = await cli(*ALL, "--dry-run")
    assert (code, body["dry_run"]) == (0, True)
    assert _seasons(body["result"]) == [("2032", "synced", 6, 0), ("2033", "synced", 10, 0)]
    assert await counts(session) == before == {"runs": 0, "staged": 0, "issues": 0, "records": 0}
    assert len(feed.paths) == 3  # a dry run still fetches


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ({"synthetic": False}, "SOURCE_NOT_ENABLED"),
        ({"uses": None}, "SOURCE_USAGE_NOT_PERMITTED"),
        (None, "UNKNOWN_SOURCE"),
    ],
)
async def test_the_licence_gate_runs_before_any_request(
    cli: Cli, feed: Feed, session: AsyncSession, source: dict[str, Any] | None, code: str
) -> None:
    if source is not None:
        await feed_source(session, **source)
    exit_code, body = await cli(*ALL)
    assert (exit_code, body["error"]["code"], feed.paths) == (1, code, [])
    assert (await counts(session))["runs"] == 0


async def test_the_limit_leaves_the_rest_remaining(
    cli: Cli, feed: Feed, session: AsyncSession
) -> None:
    await feed_source(session)
    code, body = await cli(*ALL, "--limit", "1")
    assert (code, _seasons(body["result"])) == (0, [("2032", "synced", 6, 0)])
    assert (body["result"]["remaining"], body["result"]["complete"]) == (["2033"], False)
    code, body = await cli(*ALL, "--limit", "1", "--resume")  # skipped seasons do not count
    assert _seasons(body["result"]) == [("2032", "skipped"), ("2033", "synced", 10, 0)]
    assert body["result"]["complete"] is True


async def test_a_busy_scope_stops_the_backfill(
    cli: Cli, feed: Feed, session: AsyncSession, migrated_conninfo: str
) -> None:
    source = await feed_source(session)
    lock = service.lock_name(source.id, service.season_scope("2033"))
    with psycopg.connect(migrated_conninfo, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (lock,))
        code, body = await cli(*ALL)
    assert (code, body["error"]["code"], body["failed_season"]) == (1, "RUN_IN_PROGRESS", "2033")
    assert (_seasons(body), body["remaining"]) == ([("2032", "synced", 6, 0)], ["2033"])
    assert body["provider_code"] is None


async def test_a_season_outside_the_competition_is_refused(
    cli: Cli, feed: Feed, session: AsyncSession
) -> None:
    await feed_source(session)
    code, body = await cli(*ALL, "--season-ref", "2032", "--season-ref", "1999")
    assert (code, body["error"]["code"], body["failed_season"]) == (
        1, "INGESTION_VALIDATION_ERROR", None,
    )  # fmt: skip
    assert (body["run"], feed.paths) == (None, [DISCOVERY])
    code, body = await cli(*ALL, "--season-ref", "2033")
    assert _seasons(body["result"]) == [("2033", "synced", 10, 0)]


def _main(settings: Settings, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = admin.main([*HTTP, *argv], stdout=out, stderr=err, settings_factory=lambda: settings)
    return code, out.getvalue(), err.getvalue()


def test_the_key_and_the_host_never_leak(
    migrated_database_url: str,
    migrated_conninfo: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    restore_root_logger: None,
) -> None:
    """Plain ``def``: ``admin.main`` runs its own event loop (stdout and the audit line).
    The command raises the httpx loggers to WARNING itself (they log URLs)."""

    async def setup() -> uuid.UUID:
        engine = create_async_engine(migrated_database_url, hide_parameters=True)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as db:
                return (await feed_source(db)).id
        finally:
            await engine.dispose()

    asyncio.run(setup())
    feed = Feed()
    monkeypatch.setattr(ingest, "http_transport", lambda: feed)
    caplog.set_level(logging.DEBUG)
    code, out, err = _main(_settings(migrated_database_url), "--competition-ref", COMPETITION)
    assert code == 0, out
    wrong = _settings(migrated_database_url, key="wrong-key")
    code, refused, refused_err = _main(wrong, "--season-ref", "2033")
    assert (code, json.loads(refused)["provider_code"]) == (1, "SOURCE_UNAUTHORIZED")
    assert len(feed.paths) == 4  # 3, then one unauthorized request: no retry
    with psycopg.connect(migrated_conninfo) as connection:
        stored = connection.execute(
            "SELECT (SELECT coalesce(string_agg(r::text, ''), '') FROM ingestion_run r)"
            " || (SELECT coalesce(string_agg(details::text, ''), '') FROM ingestion_issue)"
            " || (SELECT coalesce(string_agg(payload::text, ''), '') FROM source_record)"
        ).fetchone()
    assert stored is not None
    for text_ in (out, err, refused, refused_err, caplog.text, stored[0]):
        for secret in (KEY, "wrong-key", HOST):
            assert secret not in text_
