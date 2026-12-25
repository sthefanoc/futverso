"""``job_run`` (ADR-027): CHECKs and the guard through raw SQL, then the library upsert.

Guards raise SQLSTATE 23000, CHECKs 23514. Each raw statement runs in its own transaction.
"""

from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core import jobs
from futverso.core.jobs import JobStatus
from tests.integration.provenance.test_provenance_constraints import (
    CHECK,
    GUARD,
    _fails,  # pyright: ignore[reportPrivateUsage]
    _one,  # pyright: ignore[reportPrivateUsage]
)

JOB = (
    "INSERT INTO job_run (task_name, task_id, job_key, status, attempts, max_attempts,"
    " error_code, result, actor, ended_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s,"
    " 'worker:test', %s) RETURNING id"
)
NAME, KEY = "futverso.ingestion.sync_scope", "ingestion.sync:futverso-demo:season:2032"


@pytest.fixture
def connection(migrated_conninfo: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_conninfo, autocommit=True) as conn:
        yield conn


def _job(**values: object) -> tuple[object, ...]:
    row = {"task_name": NAME, "task_id": "t-job", "job_key": KEY, "status": "running",
           "attempts": 1, "max_attempts": 4, "error_code": None, "result": None,
           "ended_at": None, **values}  # fmt: skip
    return tuple(row.values())


@pytest.mark.parametrize(
    "values",
    [
        {"status": "waiting"},
        {"task_name": "celery.ping"},
        {"task_id": "has space"},
        {"task_id": ""},
        {"job_key": "No-Prefix"},
        {"status": "dead", "ended_at": "2030-01-01T00:00:00Z"},  # dead without an error code
        {"status": "running", "error_code": "SOURCE_UNAVAILABLE"},
        {"status": "retrying", "error_code": "lower_case"},
        {"status": "succeeded"},  # terminal without ended_at
        {"status": "running", "ended_at": "2030-01-01T00:00:00Z"},
        {"status": "succeeded", "ended_at": "2000-01-01T00:00:00Z"},  # before started_at
        {"attempts": 0},
        {"attempts": 6},  # max_attempts + 2
        {"max_attempts": 12},
        {"result": "[1]"},
        {"result": '{"pad": "' + "x" * 8200 + '"}'},
    ],
)
def test_checks_refuse_invalid_rows(connection: psycopg.Connection, values: dict[str, str]) -> None:
    _fails(connection, CHECK, JOB, *_job(**values))


def test_the_guard_keeps_identity_attempts_and_final_states(connection: psycopg.Connection) -> None:
    running = _one(connection, JOB, *_job(task_id="t-open", attempts=2))
    for change in (
        "task_id = 't-other'",
        "job_key = 'ingestion.sync:other'",
        "max_attempts = 5",
        "started_at = started_at - interval '1 day'",
        "actor = 'worker:other'",
        "attempts = 1",
    ):
        _fails(connection, GUARD, f"UPDATE job_run SET {change} WHERE id = %s", running)  # noqa: S608
    _fails(connection, GUARD, "DELETE FROM job_run WHERE id = %s", running)
    connection.execute(
        "UPDATE job_run SET status = 'dead', error_code = 'X', ended_at = now() WHERE id = %s",
        (running,),
    )
    _fails(
        connection, GUARD,
        "UPDATE job_run SET status = 'running', error_code = NULL, ended_at = NULL WHERE id = %s",
        running,
    )  # fmt: skip
    _fails(connection, GUARD, "UPDATE job_run SET error_code = 'Y' WHERE id = %s", running)


async def _begin(session: AsyncSession, task_id: str, max_attempts: int = 2) -> jobs.JobRun | None:
    job = await jobs.begin_attempt(
        session, task_name=NAME, task_id=task_id, job_key=KEY, max_attempts=max_attempts,
        actor="worker:test",
    )  # fmt: skip
    await session.commit()
    return job


async def test_begin_attempt_counts_deliveries_and_never_reopens(session: AsyncSession) -> None:
    first = await _begin(session, "t-upsert")
    assert first is not None
    assert (first.status, first.attempts, first.error_code) == ("running", 1, None)
    assert await jobs.mark_retrying(session, first.id, error_code="SOURCE_UNAVAILABLE")
    await session.commit()
    second = await _begin(session, "t-upsert")
    assert second is not None
    assert (second.id, second.status, second.attempts, second.error_code) == (
        first.id, "running", 2, None,
    )  # fmt: skip
    third = await _begin(session, "t-upsert")  # a crash redelivery: capped one past the max
    fourth = await _begin(session, "t-upsert")
    assert (third and third.attempts, fourth and fourth.attempts) == (3, 3)
    assert await jobs.finish(session, first.id, status=JobStatus.SUCCEEDED, result={"run": None})
    await session.commit()
    assert await _begin(session, "t-upsert") is None
    stored = await jobs.by_task_id(session, "t-upsert")
    assert stored is not None
    assert (stored.status, stored.attempts, stored.result) == ("succeeded", 3, {"run": None})
    assert not await jobs.finish(session, first.id, status=JobStatus.DEAD, error_code="LATE")
    assert not await jobs.mark_retrying(session, first.id, error_code="LATE")


async def test_recent_jobs_are_newest_first(
    session: AsyncSession, connection: psycopg.Connection
) -> None:
    insert = (
        "INSERT INTO job_run (task_name, task_id, job_key, status, attempts, max_attempts,"
        " actor, started_at) VALUES (%s, %s, %s, 'running', 1, 1, 'worker:test', %s)"
        " RETURNING id"
    )
    days = (3, 1, 2)
    ids = [_one(connection, insert, NAME, f"t-{d}", KEY, f"2026-12-{d:02d}T00:00Z") for d in days]
    listed = await jobs.recent_for_key(session, KEY, limit=2)
    assert [job.id for job in listed] == [ids[0], ids[2]]
    assert await jobs.recent_for_key(session, "ingestion.sync:none", limit=5) == []


async def test_invalid_codes_and_statuses_are_refused_before_sql(session: AsyncSession) -> None:
    job = await _begin(session, "t-args")
    assert job is not None
    with pytest.raises(ValueError, match="UPPER_SNAKE_CASE"):
        await jobs.mark_retrying(session, job.id, error_code="not a code")
    with pytest.raises(ValueError, match="terminal"):
        await jobs.finish(session, job.id, status=JobStatus.RETRYING)
