"""The scheduled sync task against PostgreSQL (ADR-027), applied eagerly (fictional data).

Plain ``def`` tests: the task runs its own ``asyncio.run``, which cannot nest inside
pytest-asyncio's loop, so the data is set up through a private ``asyncio.run`` too.
Retries run at once in eager mode (no sleeping); a held advisory lock makes the busy scope
deterministic. Lists are compared with an explicit ORDER BY or as sets.
"""

import asyncio
import io
import json
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from futverso.cli import admin
from futverso.core.config import ScheduledScope, get_settings
from futverso.modules.ingestion import service
from futverso.modules.ingestion.contract import ProviderUnavailableError
from futverso.modules.ingestion.http_client import SourceRateLimitedError
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.workers import ingestion
from tests.integration.ingestion.builders import (
    FIXTURES,
    LEAGUE,
    SLUG,
    FailingProvider,
    feed_source,
)

SCOPE = {"source": SLUG, "season_ref": "2033", "file": LEAGUE.name}


@pytest.fixture
def db(
    migrated_database_url: str, migrated_conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str], list[tuple[Any, ...]]]:
    """Points the task's settings at the migrated database; returns a query helper."""
    monkeypatch.setenv("DATABASE_URL", migrated_database_url)
    monkeypatch.setenv("INGEST_FILES_DIR", str(FIXTURES))
    get_settings.cache_clear()

    def query(statement: str) -> list[tuple[Any, ...]]:
        with psycopg.connect(migrated_conninfo) as connection:
            return connection.execute(cast(LiteralString, statement)).fetchall()

    return query


def _setup[T](url: str, build: Callable[[AsyncSession], Awaitable[T]]) -> T:
    async def run() -> T:
        engine = create_async_engine(url, hide_parameters=True)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                return await build(session)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _source(url: str, **kwargs: Any) -> uuid.UUID:
    return _setup(url, lambda session: feed_source(session, **kwargs)).id


def _job(task_id: str | None = None, **kwargs: Any) -> dict[str, Any]:
    task_id = task_id or f"task-{uuid.uuid4()}"
    return ingestion.sync_scope.apply(kwargs={**SCOPE, **kwargs}, task_id=task_id).get()


def _count(db: Callable[[str], list[tuple[Any, ...]]], table: str, where: str = "true") -> int:
    return db(f"SELECT count(*) FROM {table} WHERE {where}")[0][0]  # noqa: S608 - test literals


def test_a_job_stages_and_reconciles_but_never_publishes(
    db: Callable[[str], list[tuple[Any, ...]]], migrated_database_url: str
) -> None:
    _source(migrated_database_url)
    first = _job("task-first")
    assert (first["status"], first["attempts"], first["task_id"]) == ("succeeded", 1, "task-first")
    run, reconciled = first["run"], first["reconciliation"]
    assert (run["status"], run["records_staged"]) == ("succeeded", 30)
    assert reconciled["outcomes"]["unresolved"] == 30
    assert db("SELECT created_by FROM ingestion_run") == [("worker:ingest-schedule",)]
    job = "SELECT task_id, status, attempts, error_code, result->'run'->>'run_id' FROM job_run"
    assert db(job) == [("task-first", "succeeded", 1, None, run["run_id"])]
    assert _count(db, "dataset_release") == 0
    assert _count(db, "staging_record", "validation_state = 'published'") == 0

    again = _job()  # the next tick: idempotent by checksum
    assert (again["status"], again["run"]["records_staged"], again["run"]["records_unchanged"]) == (
        "succeeded", 0, 30,
    )  # fmt: skip
    duplicate = _job("task-first")  # a redelivery of a finished message
    assert (duplicate["status"], duplicate["duplicate"], duplicate["job_id"]) == (
        "succeeded", True, first["job_id"],
    )  # fmt: skip
    assert _count(db, "ingestion_run") == 2
    assert _count(db, "job_run") == 2
    assert _count(db, "dataset_release") == 0


def test_a_busy_scope_is_skipped_without_a_run(
    db: Callable[[str], list[tuple[Any, ...]]], migrated_database_url: str, migrated_conninfo: str
) -> None:
    source_id = _source(migrated_database_url)
    lock = service.lock_name(source_id, service.season_scope("2033"))
    with psycopg.connect(migrated_conninfo, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (lock,))
        result = _job()
        holder.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (lock,))
    assert (result["status"], result["error_code"], result["attempts"]) == (
        "skipped", "RUN_IN_PROGRESS", 1,
    )  # fmt: skip
    assert _count(db, "ingestion_run") == 0
    assert db("SELECT status, error_code, ended_at IS NOT NULL FROM job_run") == [
        ("skipped", "RUN_IN_PROGRESS", True)
    ]


def test_a_transient_failure_is_retried_then_dead_lettered(
    db: Callable[[str], list[tuple[Any, ...]]],
    migrated_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGEST_SYNC_MAX_RETRIES", "2")
    _source(migrated_database_url)

    def failing(path: Path, /, *, source_slug: str) -> FailingProvider:
        inner = SyntheticCsvProvider(path, source_slug=source_slug)
        return FailingProvider(inner, fail_on=1, error=ProviderUnavailableError("down"))

    monkeypatch.setattr(ingestion, "provider_factory", failing)
    result = _job()
    assert (result["status"], result["error_code"], result["attempts"]) == (
        "dead", "SOURCE_UNAVAILABLE", 3,
    )  # fmt: skip
    assert db("SELECT status, error_code, count(*) FROM ingestion_run GROUP BY 1, 2") == [
        ("failed", "SOURCE_UNAVAILABLE", 3)
    ]
    assert db("SELECT status, attempts, max_attempts FROM job_run") == [("dead", 3, 3)]


@pytest.mark.parametrize(("retry_after", "countdown"), [(300, 300), (5000, 600), (None, 30)])
def test_a_rate_limited_source_stretches_the_retry_countdown(
    db: Callable[[str], list[tuple[Any, ...]]],
    migrated_database_url: str,
    retry_after: float | None,
    countdown: int,
) -> None:
    """The source's ``Retry-After`` reaches the job countdown, capped at 600 s (ADR-028)."""
    _source(migrated_database_url)
    error = SourceRateLimitedError("slow down", retry_after_s=retry_after)

    def limited(path: Path, /, *, source_slug: str) -> FailingProvider:
        return FailingProvider(SyntheticCsvProvider(path, source_slug=source_slug), 1, error)

    work = ingestion.execute(
        get_settings(), task_id="task-rate-limited", scope=ScheduledScope(**SCOPE),
        actor="worker:test", max_attempts=4, factory=limited,
    )  # fmt: skip
    result = asyncio.run(work)
    assert (result["status"], result["error_code"], result["attempts"]) == (
        "retrying", "SOURCE_RATE_LIMITED", 1,
    )  # fmt: skip
    assert result["retry_in_s"] == countdown
    assert db("SELECT status, error_code FROM ingestion_run") == [("failed", "SOURCE_RATE_LIMITED")]


@pytest.mark.parametrize(
    ("source", "scope", "code"),
    [
        (None, {"source": "no-such-source"}, "UNKNOWN_SOURCE"),
        ({"synthetic": False}, {}, "SOURCE_NOT_ENABLED"),
        ({"uses": None}, {}, "SOURCE_USAGE_NOT_PERMITTED"),
        ({}, {"file": "missing-feed.csv"}, "FILE_NOT_ALLOWED"),
    ],
)
def test_refusals_are_dead_lettered_after_one_attempt(
    db: Callable[[str], list[tuple[Any, ...]]],
    migrated_database_url: str,
    source: dict[str, Any] | None,
    scope: dict[str, str],
    code: str,
) -> None:
    if source is not None:
        _source(migrated_database_url, **source)
    result = _job(**scope)
    assert (result["status"], result["error_code"], result["attempts"]) == ("dead", code, 1)
    assert _count(db, "ingestion_run") == 0
    assert db("SELECT status, error_code, attempts FROM job_run") == [("dead", code, 1)]


def test_a_poison_message_ends_dead_without_running(
    db: Callable[[str], list[tuple[Any, ...]]],
    migrated_database_url: str,
    migrated_conninfo: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _source(migrated_database_url)
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO job_run (task_name, task_id, job_key, status, attempts, max_attempts,"
            " actor) VALUES (%s, 'task-poison', %s, 'running', 4, 4, 'worker:ingest-schedule')",
            ("futverso.ingestion.sync_scope", f"ingestion.sync:{SLUG}:season:2033"),
        )

    def never(path: Path, /, *, source_slug: str) -> SyntheticCsvProvider:
        raise AssertionError("the provider must not be built")

    monkeypatch.setattr(ingestion, "provider_factory", never)
    result = _job("task-poison")
    assert (result["status"], result["error_code"], result["attempts"]) == (
        "dead", "ATTEMPTS_EXHAUSTED", 5,
    )  # fmt: skip
    assert _count(db, "ingestion_run") == 0


def test_ingest_report_lists_the_scope_jobs_newest_first(
    db: Callable[[str], list[tuple[Any, ...]]], migrated_database_url: str
) -> None:
    _source(migrated_database_url)
    for _ in range(2):
        _job()
    _job(actor="cli:ops")
    out = io.StringIO()
    args = admin.parse_args(["ingest", "report", "--source", SLUG, "--season-ref", "2033"])
    assert asyncio.run(admin.run(args, stdout=out)) == 0
    report = json.loads(out.getvalue())["result"]
    expected = db(
        "SELECT id::text, status, attempts FROM job_run ORDER BY started_at DESC, id DESC LIMIT 5"
    )
    assert [(job["job_id"], job["status"], job["attempts"]) for job in report["jobs"]] == expected
    assert {job["task_name"] for job in report["jobs"]} == {"futverso.ingestion.sync_scope"}
    assert report["run"]["created_by"] == "cli:ops"  # the latest run
    assert {row[0] for row in db("SELECT created_by FROM ingestion_run")} == {
        "worker:ingest-schedule", "cli:ops",
    }  # fmt: skip
