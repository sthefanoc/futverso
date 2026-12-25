"""Scheduled ingestion sync: ``futverso.ingestion.sync_scope`` (ADR-027).

One delivery runs one ``asyncio.run()`` (ADR-005 amendment): it counts the attempt in
``job_run`` and commits that first, then syncs and reconciles the scope under the
ingestion scope lock, then records the outcome. Transient failures are retried with a
deterministic exponential backoff, stretched by the source's ``Retry-After`` (ADR-028),
at most ``INGEST_SYNC_MAX_RETRIES`` times; anything else ends ``dead`` (the logical dead
letter) on the first attempt. The task never publishes. Logs carry ids, codes and
counters only: never a path, a URL or a message.
"""

import asyncio
import contextlib
import logging
import math
from dataclasses import dataclass
from typing import Any, Literal

from celery import Task, shared_task
from celery.exceptions import SoftTimeLimitExceeded
from pydantic import ValidationError
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError

from futverso.core import jobs
from futverso.core.config import ScheduledScope, Settings, get_settings
from futverso.core.errors import AppError
from futverso.modules.ingestion import scheduled
from futverso.modules.ingestion.errors import IngestionSourceError, RunInProgressError
from futverso.modules.ingestion.scheduled import ProviderFactory
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.workers.db import task_session
from futverso.workers.scheduler import SYNC_TASK

SCHEDULE_ACTOR = "worker:ingest-schedule"
MAX_BACKOFF_SECONDS = 600
INVALID_ARGUMENTS = "INVALID_JOB_ARGUMENTS"

logger = logging.getLogger("futverso.workers")

# Read on every call, so tests can swap the provider; production always uses the CSV feed.
provider_factory: ProviderFactory = SyntheticCsvProvider


@dataclass(frozen=True, slots=True)
class Outcome:
    kind: Literal["skipped", "retry", "dead"]
    error_code: str
    retry_after_s: float | None = None


def classify(exc: BaseException) -> Outcome:
    """How a failed attempt ends: only transient failures are retried, never a bug."""
    if isinstance(exc, RunInProgressError):  # the holder is doing the work already
        return Outcome("skipped", exc.code)
    if isinstance(exc, IngestionSourceError):
        kind = "retry" if exc.retryable else "dead"
        return Outcome(kind, exc.provider_code, exc.retry_after_s)
    if isinstance(exc, AppError):
        return Outcome("dead", exc.code)
    if isinstance(exc, OperationalError | InterfaceError | OSError):
        return Outcome("retry", "DATABASE_UNAVAILABLE")
    if isinstance(exc, SoftTimeLimitExceeded):
        return Outcome("retry", "TIME_LIMIT")
    return Outcome("dead", "INTERNAL_ERROR")


def backoff_seconds(attempt: int) -> int:
    """Seconds before the retry that follows ``attempt`` (1-based): 30, 60, 120, ... 600."""
    return min(MAX_BACKOFF_SECONDS, 30 * 2 ** (attempt - 1))


def retry_countdown(attempt: int, retry_after_s: float | None = None) -> int:
    """The backoff, stretched to the source's ``Retry-After``; still at most 600 s (ADR-028)."""
    wait = max(backoff_seconds(attempt), math.ceil(retry_after_s or 0))
    return min(MAX_BACKOFF_SECONDS, wait)


def _ended(job: tuple[str, int] | None, status: str, **extra: Any) -> dict[str, Any]:
    """The task's result: ``job`` is the job's (id, attempts), when it was recorded."""
    return {
        "job_id": None if job is None else job[0],
        "status": status,
        "attempts": None if job is None else job[1],
        "error_code": None,
        "run": None,
        "reconciliation": None,
        **extra,
    }


def _dead_letter(result: dict[str, Any]) -> dict[str, Any]:
    logger.error(
        "ingestion job dead-lettered",
        extra={k: result[k] for k in ("job_id", "error_code")} | {"attempt": result["attempts"]},
    )
    return result


async def execute(
    settings: Settings,
    *,
    task_id: str,
    scope: ScheduledScope,
    actor: str,
    max_attempts: int,
    factory: ProviderFactory,
) -> dict[str, Any]:
    """One delivery of the task; returns its result (``retrying`` asks for a retry)."""
    key = scheduled.sync_job_key(scope.source, scope.season_ref)
    async with task_session(settings) as session:
        job = await jobs.begin_attempt(
            session, task_name=SYNC_TASK, task_id=task_id, job_key=key,
            max_attempts=max_attempts, actor=actor,
        )  # fmt: skip
        if job is None:  # a redelivery after the job ended: nothing to do
            stored = await jobs.by_task_id(session, task_id)
            await session.commit()
            assert stored is not None  # noqa: S101 - the upsert conflicted with this row
            return _ended((str(stored.id), stored.attempts), stored.status, duplicate=True)
        # Plain values from here on: a rollback expires the ORM object.
        job_id, attempt = job.id, job.attempts
        ref = (str(job_id), attempt)
        await session.commit()  # the attempt counts even if this worker dies now
        extra = {"job_id": ref[0], "job_key": key, "attempt": attempt}
        logger.info("ingestion job started", extra=extra)
        if attempt > max_attempts:  # a poison message: every delivery died mid-task
            await jobs.finish(
                session, job_id, status=jobs.JobStatus.DEAD, error_code="ATTEMPTS_EXHAUSTED"
            )
            await session.commit()
            return _ended(ref, "dead", error_code="ATTEMPTS_EXHAUSTED")
        try:
            synced = await scheduled.sync_scope(
                session, settings=settings, source=scope.source, season_ref=scope.season_ref,
                file=scope.file, actor=actor, provider_factory=factory,
            )  # fmt: skip
        except Exception as exc:  # classified: SoftTimeLimitExceeded is an Exception too
            outcome = classify(exc)
            logger.info(
                "ingestion job attempt failed",
                extra={**extra, "error_code": outcome.error_code, "error_type": type(exc).__name__},
            )
            with contextlib.suppress(SQLAlchemyError, OSError):
                await session.rollback()
            if outcome.kind == "retry" and attempt < max_attempts:
                # Best effort: if the database is down the retry still happens, and the
                # next delivery counts its attempt.
                with contextlib.suppress(SQLAlchemyError, OSError):
                    await jobs.mark_retrying(session, job_id, error_code=outcome.error_code)
                    await session.commit()
                return _ended(
                    ref, "retrying", error_code=outcome.error_code,
                    retry_in_s=retry_countdown(attempt, outcome.retry_after_s),
                )  # fmt: skip
            status = jobs.JobStatus.SKIPPED if outcome.kind == "skipped" else jobs.JobStatus.DEAD
            await jobs.finish(session, job_id, status=status, error_code=outcome.error_code)
            await session.commit()
            return _ended(ref, status.value, error_code=outcome.error_code)
        result = synced.as_dict()
        await jobs.finish(session, job_id, status=jobs.JobStatus.SUCCEEDED, result=result)
        await session.commit()
        run = synced.run
        logger.info(
            "ingestion job finished",
            extra={
                **extra, "outcome": "succeeded", "run_id": str(run.run_id),
                "records_staged": run.records_staged, "records_unchanged": run.records_unchanged,
                "records_rejected": run.records_rejected,
            },
        )  # fmt: skip
        return _ended(ref, "succeeded", **result)


@shared_task(bind=True, name=SYNC_TASK, acks_late=True, ignore_result=False)
def sync_scope(self: Task[..., dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    """Sync and reconcile one scope: ``{"source", "season_ref", "file", "actor"?}``.

    Returns ids, statuses and counters only. ``dead`` is returned, not raised, so a
    caller waiting for the result reads the outcome.
    """
    task_id = str(self.request.id)
    try:
        actor = kwargs.pop("actor", None) or SCHEDULE_ACTOR
        scope = ScheduledScope.model_validate(kwargs)
        if not isinstance(actor, str) or jobs.ACTOR.fullmatch(actor) is None:
            raise ValueError("invalid actor")
    except (ValidationError, ValueError):
        logger.error("ingestion job rejected", extra={"error_code": INVALID_ARGUMENTS})
        return {"task_id": task_id, "status": "rejected", "error_code": INVALID_ARGUMENTS}
    settings = get_settings()
    max_attempts = settings.INGEST_SYNC_MAX_RETRIES + 1
    try:
        work = execute(
            settings, task_id=task_id, scope=scope, actor=actor,
            max_attempts=max_attempts, factory=provider_factory,
        )  # fmt: skip
        result = asyncio.run(work)
    except Exception as exc:  # the attempt could not even be recorded (database down)
        outcome = classify(exc)
        retries = int(self.request.retries or 0)
        logger.warning("ingestion job not recorded", extra={"error_type": type(exc).__name__})
        if outcome.kind == "retry" and retries < max_attempts - 1:
            result = _ended(
                None, "retrying", error_code=outcome.error_code,
                retry_in_s=retry_countdown(retries + 1, outcome.retry_after_s),
            )  # fmt: skip
        else:
            result = _ended(None, "dead", error_code=outcome.error_code)
    result["task_id"] = task_id
    if result["status"] == "retrying":
        logger.info(
            "ingestion job retry scheduled",
            extra={k: result[k] for k in ("job_id", "error_code", "retry_in_s")},
        )
        # ``expires`` only drops a stale beat tick before it starts; a retry would inherit
        # it and be revoked unrun, leaving the job ``retrying`` forever.
        raise self.retry(
            countdown=result["retry_in_s"],
            max_retries=max_attempts - 1,
            expires=None,  # pyright: ignore[reportArgumentType] - None clears it (Celery 5.7)
        )
    if result["status"] == "dead" and not result.get("duplicate"):
        return _dead_letter(result)
    return result
