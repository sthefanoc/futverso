"""The scheduled sync task without a database or broker: classification, backoff and the
retry loop (eager ``apply`` re-runs a retry at once, so nothing sleeps)."""

import io
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.exc import InterfaceError, OperationalError

from futverso.core.logging import JsonFormatter
from futverso.modules.ingestion.errors import (
    IngestionSourceError,
    RunInProgressError,
    SourceNotEnabledError,
    UnknownSourceError,
)
from futverso.modules.ingestion.feeds import FeedNotAllowedError
from futverso.workers import ingestion
from futverso.workers.ingestion import Outcome, backoff_seconds, classify, retry_countdown
from tests.conftest import UNREACHABLE_DATABASE_URL

FEED = "zz-feed-marker.csv"
# The HTTP harness codes that are never retried (ADR-028).
HTTP_DEAD = (
    "HOST_NOT_ALLOWED", "HTTP_NOT_CONFIGURED", "UNEXPECTED_REDIRECT", "SOURCE_UNAUTHORIZED",
    "SOURCE_NOT_FOUND", "SOURCE_REJECTED_REQUEST", "RESPONSE_TOO_LARGE", "REQUEST_BUDGET_EXHAUSTED",
)  # fmt: skip
KWARGS = {"source": "futverso-demo", "season_ref": "2032", "file": FEED}


def test_backoff_doubles_from_30_seconds_up_to_10_minutes() -> None:
    assert [backoff_seconds(n) for n in range(1, 8)] == [30, 60, 120, 240, 480, 600, 600]


@pytest.mark.parametrize(
    ("attempt", "retry_after", "expected"),
    [(1, None, 30), (1, 0.2, 30), (1, 300, 300), (1, 299.1, 300), (1, 5000, 600), (3, 60, 120)],
)
def test_retry_after_stretches_the_backoff_up_to_10_minutes(
    attempt: int, retry_after: float | None, expected: int
) -> None:
    assert retry_countdown(attempt, retry_after) == expected


def test_an_unrecorded_attempt_also_honours_retry_after(
    monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO
) -> None:
    limited = IngestionSourceError("SOURCE_RATE_LIMITED", "slow", retryable=True, retry_after_s=90)
    monkeypatch.setattr(ingestion, "execute", FakeExecute(limited, {"status": "succeeded"}))
    assert _apply(**KWARGS)["status"] == "succeeded"
    assert '"retry_in_s": 90' in worker_log.getvalue()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RunInProgressError("busy"), Outcome("skipped", "RUN_IN_PROGRESS")),
        (
            IngestionSourceError("SOURCE_UNAVAILABLE", "down", retryable=True),
            Outcome("retry", "SOURCE_UNAVAILABLE"),
        ),
        (IngestionSourceError("INVALID_SCHEMA", "bad"), Outcome("dead", "INVALID_SCHEMA")),
        (UnknownSourceError("none"), Outcome("dead", "UNKNOWN_SOURCE")),
        (FeedNotAllowedError(), Outcome("dead", "FILE_NOT_ALLOWED")),
        (SourceNotEnabledError("no"), Outcome("dead", "SOURCE_NOT_ENABLED")),
        (OperationalError("SELECT", {}, Exception()), Outcome("retry", "DATABASE_UNAVAILABLE")),
        (InterfaceError("SELECT", {}, Exception()), Outcome("retry", "DATABASE_UNAVAILABLE")),
        (ConnectionRefusedError(), Outcome("retry", "DATABASE_UNAVAILABLE")),
        (SoftTimeLimitExceeded(), Outcome("retry", "TIME_LIMIT")),
        (KeyError("bug"), Outcome("dead", "INTERNAL_ERROR")),
        # HTTP harness codes (ADR-028): the provider's flag decides; Retry-After is kept.
        (
            IngestionSourceError("SOURCE_RATE_LIMITED", "slow", retryable=True, retry_after_s=90),
            Outcome("retry", "SOURCE_RATE_LIMITED", 90),
        ),
        (
            IngestionSourceError("SOURCE_TIMEOUT", "slow", retryable=True),
            Outcome("retry", "SOURCE_TIMEOUT"),
        ),
        *[(IngestionSourceError(code, "no"), Outcome("dead", code)) for code in HTTP_DEAD],
    ],
)
def test_classify(error: BaseException, expected: Outcome) -> None:
    assert classify(error) == expected


@pytest.fixture
def worker_log(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    monkeypatch.setenv("DATABASE_URL", UNREACHABLE_DATABASE_URL)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("futverso.workers")
    logger.addHandler(handler)
    level = logger.level
    logger.setLevel(logging.INFO)
    yield stream
    logger.removeHandler(handler)
    logger.setLevel(level)


class FakeExecute:
    """Replaces ``execute``: plays ``outcomes`` in order (a dict is returned, else raised)."""

    def __init__(self, *outcomes: dict[str, Any] | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, settings: Any, **kwargs: Any) -> dict[str, Any]:
        del settings
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return dict(outcome)


def _retrying(attempt: int) -> dict[str, Any]:
    return {"job_id": "j-1", "status": "retrying", "attempts": attempt,
            "error_code": "SOURCE_UNAVAILABLE", "retry_in_s": backoff_seconds(attempt)}  # fmt: skip


def _apply(**kwargs: Any) -> Any:
    return ingestion.sync_scope.apply(kwargs=kwargs, task_id="task-1").get()


def test_retries_keep_the_task_id_until_the_job_succeeds(
    monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO
) -> None:
    fake = FakeExecute(_retrying(1), _retrying(2), {"job_id": "j-1", "status": "succeeded"})
    monkeypatch.setattr(ingestion, "execute", fake)
    result = _apply(**KWARGS)
    assert (result["status"], result["task_id"]) == ("succeeded", "task-1")
    assert [call["task_id"] for call in fake.calls] == ["task-1"] * 3
    assert {call["max_attempts"] for call in fake.calls} == {4}  # 3 retries by default
    assert fake.calls[0]["actor"] == ingestion.SCHEDULE_ACTOR
    assert fake.calls[0]["scope"].file == FEED
    log = worker_log.getvalue()
    assert log.count('"ingestion job retry scheduled"') == 2
    assert '"retry_in_s": 60' in log
    assert FEED not in log


def test_a_retry_drops_the_beat_expiry(
    monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO
) -> None:
    """A retry must not inherit the tick's ``expires``: it would be revoked unrun."""
    task_class = Task  # the task classes inherit it
    original = task_class.signature_from_request
    retries: list[dict[str, Any]] = []

    def spy(self: Any, *args: Any, **options: Any) -> Any:
        retries.append(options)
        return original(self, *args, **options)

    monkeypatch.setattr(task_class, "signature_from_request", spy)
    monkeypatch.setattr(ingestion, "execute", FakeExecute(_retrying(1), {"status": "succeeded"}))
    assert _apply(**KWARGS)["status"] == "succeeded"
    assert len(retries) == 1
    assert "expires" in retries[0]
    assert retries[0]["expires"] is None
    assert retries[0]["countdown"] == 30
    assert '"retry_in_s": 30' in worker_log.getvalue()


def test_a_database_outage_is_retried_then_dead_lettered(
    monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO
) -> None:
    monkeypatch.setenv("INGEST_SYNC_MAX_RETRIES", "1")
    down = OperationalError("SELECT", {}, Exception("password=hunter2"))
    fake = FakeExecute(down, down)
    monkeypatch.setattr(ingestion, "execute", fake)
    result = _apply(**KWARGS, actor="cli:ops")
    assert (result["status"], result["error_code"], result["job_id"]) == (
        "dead", "DATABASE_UNAVAILABLE", None,
    )  # fmt: skip
    assert len(fake.calls) == 2
    assert fake.calls[0]["actor"] == "cli:ops"
    log = worker_log.getvalue()
    assert '"ingestion job dead-lettered"' in log
    assert '"level": "ERROR"' in log
    assert "hunter2" not in log


def test_a_bug_is_never_retried(monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO) -> None:
    fake = FakeExecute(KeyError("secret detail"))
    monkeypatch.setattr(ingestion, "execute", fake)
    result = _apply(**KWARGS)
    assert (result["status"], result["error_code"]) == ("dead", "INTERNAL_ERROR")
    assert len(fake.calls) == 1
    assert "secret detail" not in worker_log.getvalue()


def test_a_duplicate_of_a_dead_job_is_not_alerted_again(
    monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO
) -> None:
    fake = FakeExecute({"job_id": "j-1", "status": "dead", "duplicate": True})
    monkeypatch.setattr(ingestion, "execute", fake)
    assert _apply(**KWARGS)["status"] == "dead"
    assert "dead-lettered" not in worker_log.getvalue()


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {**KWARGS, "file": "../zz-feed-marker.csv"},
        {**KWARGS, "source": "Zz_Marker"},
        {**KWARGS, "unexpected": "zz-marker"},
        {**KWARGS, "actor": "Zz Marker"},
        {**KWARGS, "actor": 7},
    ],
)
def test_invalid_arguments_are_rejected_without_running(
    monkeypatch: pytest.MonkeyPatch, worker_log: io.StringIO, kwargs: dict[str, Any]
) -> None:
    fake = FakeExecute()
    monkeypatch.setattr(ingestion, "execute", fake)
    result = _apply(**kwargs)
    assert result == {
        "task_id": "task-1", "status": "rejected", "error_code": "INVALID_JOB_ARGUMENTS"
    }  # fmt: skip
    assert fake.calls == []
    log = worker_log.getvalue()
    assert '"INVALID_JOB_ARGUMENTS"' in log
    assert "zz-" not in log.lower()
