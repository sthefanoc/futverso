"""Background job outcomes (ADR-027): one ``job_run`` row per Celery message.

Shared infrastructure, like the outbox: no foreign key to module tables and no import of
a module or of Celery. The row's ``task_id`` (the Celery message id) is the idempotency
key across redeliveries and retries; ``attempts`` counts deliveries, so a message that
keeps killing its worker ends ``dead`` instead of looping (the poison-message guard);
``dead`` is the logical dead letter. Nothing here commits: the caller owns the
transaction.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    func,
    null,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from futverso.core.db import Base

MAX_ATTEMPTS = 11
ACTOR = re.compile(r"[a-z][a-z0-9._:-]{0,79}")  # the actor_format check
_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


class JobStatus(StrEnum):
    RUNNING = "running"
    RETRYING = "retrying"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    DEAD = "dead"


OPEN = (JobStatus.RUNNING, JobStatus.RETRYING)
TERMINAL = frozenset({JobStatus.SUCCEEDED, JobStatus.SKIPPED, JobStatus.DEAD})


class JobRun(Base):
    """One message's attempts and outcome. A trigger keeps its identity and final state."""

    __tablename__ = "job_run"
    __table_args__ = (
        CheckConstraint(r"task_name ~ '^futverso(\.[a-z][a-z0-9_]*){2}$'", name="task_name_format"),
        CheckConstraint(r"task_id ~ '^[^[:space:][:cntrl:]]+$'", name="task_id_format"),
        CheckConstraint(
            r"job_key ~ '^[a-z][a-z0-9_.]{0,31}:[A-Za-z0-9][A-Za-z0-9._:/-]*$'",
            name="job_key_format",
        ),
        CheckConstraint(
            "status IN ('running', 'retrying', 'succeeded', 'skipped', 'dead')",
            name="status_valid",
        ),
        CheckConstraint(f"max_attempts BETWEEN 1 AND {MAX_ATTEMPTS}", name="max_attempts_range"),
        # One slot past max_attempts: a poison message is recorded as dead on that delivery.
        CheckConstraint("attempts BETWEEN 1 AND max_attempts + 1", name="attempts_range"),
        CheckConstraint(r"error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'", name="error_code_format"),
        CheckConstraint(
            "(status IN ('retrying', 'skipped', 'dead')) = (error_code IS NOT NULL)",
            name="error_code_iff_failure",
        ),
        CheckConstraint(
            "jsonb_typeof(result) = 'object' AND octet_length(result::text) <= 8192",
            name="result_small_object",
        ),
        CheckConstraint(r"actor ~ '^[a-z][a-z0-9._:-]{0,79}$'", name="actor_format"),
        CheckConstraint(
            "(status IN ('succeeded', 'skipped', 'dead')) = (ended_at IS NOT NULL)",
            name="ended_iff_terminal",
        ),
        CheckConstraint("ended_at >= started_at", name="ended_after_started"),
        Index("ix_job_run_job_key_started_at", "job_key", "started_at"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    task_name: Mapped[str] = mapped_column(String(80))
    task_id: Mapped[str] = mapped_column(String(155), unique=True)
    job_key: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    max_attempts: Mapped[int] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    actor: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


async def begin_attempt(
    session: AsyncSession,
    *,
    task_name: str,
    task_id: str,
    job_key: str,
    max_attempts: int,
    actor: str,
) -> JobRun | None:
    """Count one delivery of ``task_id`` and return its row, or ``None`` if it is final.

    One atomic upsert: the first delivery inserts ``running`` with attempt 1; a retry or
    a redelivery of an open row increments ``attempts`` (capped one past
    ``max_attempts``: the caller then records ``ATTEMPTS_EXHAUSTED``). A terminal row is
    never reopened, so a redelivery after completion changes nothing.
    """
    statement = (
        insert(JobRun)
        .values(
            task_name=task_name,
            task_id=task_id,
            job_key=job_key,
            status=JobStatus.RUNNING,
            attempts=1,
            max_attempts=max_attempts,
            actor=actor,
        )
        .on_conflict_do_update(
            index_elements=[JobRun.task_id],
            set_={
                "attempts": func.least(JobRun.attempts + 1, JobRun.max_attempts + 1),
                "status": JobStatus.RUNNING.value,
                "error_code": None,
                "updated_at": func.now(),
            },
            where=JobRun.status.in_(OPEN),
        )
        .returning(JobRun)
    )
    rows = await session.scalars(statement, execution_options={"populate_existing": True})
    return rows.one_or_none()


async def by_task_id(session: AsyncSession, task_id: str) -> JobRun | None:
    return await session.scalar(select(JobRun).where(JobRun.task_id == task_id))


async def _close(
    session: AsyncSession,
    job_id: uuid.UUID,
    status: JobStatus,
    error_code: str | None,
    **values: Any,
) -> bool:
    if error_code is not None and _ERROR_CODE.fullmatch(error_code) is None:
        raise ValueError("error_code must be an UPPER_SNAKE_CASE code")
    result = await session.execute(
        update(JobRun)
        .where(JobRun.id == job_id, JobRun.status.in_(OPEN))
        .values(status=status, error_code=error_code, updated_at=func.now(), **values)
        .returning(JobRun.id)
    )
    return result.first() is not None


async def finish(
    session: AsyncSession,
    job_id: uuid.UUID,
    *,
    status: JobStatus,
    error_code: str | None = None,
    result: Mapping[str, Any] | None = None,
) -> bool:
    """End an open job (``succeeded``, ``skipped`` or ``dead``); False if it was not open."""
    if status not in TERMINAL:
        raise ValueError("finish takes a terminal status")
    return await _close(
        session, job_id, status, error_code,
        result=null() if result is None else dict(result), ended_at=func.now(),
    )  # fmt: skip


async def mark_retrying(session: AsyncSession, job_id: uuid.UUID, *, error_code: str) -> bool:
    """Record a transient failure that will be retried; False if the job was not open."""
    return await _close(session, job_id, JobStatus.RETRYING, error_code)


async def recent_for_key(session: AsyncSession, job_key: str, *, limit: int) -> Sequence[JobRun]:
    """The key's latest jobs, newest first (``ix_job_run_job_key_started_at``)."""
    rows = await session.scalars(
        select(JobRun)
        .where(JobRun.job_key == job_key)
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
        .limit(limit)
    )
    return rows.all()
