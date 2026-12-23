"""Transactional outbox (ADR-020): domain events written in the same transaction as the
change they announce, and claimed later by a relay.

Shared infrastructure: no foreign key to module tables and no import of a module. The
relay (a Celery task), its schedule and the consumers arrive with Stages 03 and 04; this
module only offers the library functions they will use. Nothing here commits: the caller
owns the transaction.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Select,
    String,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from futverso.core.db import Base

DATA_CHANGED = "data.changed"
"""Emitted once per dataset release: derived data (standings, caches) may be stale."""

PENDING_INDEX = "ix_outbox_event_pending"
_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


class OutboxEvent(Base):
    """One event. Only its delivery state changes, and a trigger enforces that."""

    __tablename__ = "outbox_event"
    __table_args__ = (
        CheckConstraint(
            r"event_type ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$'", name="event_type_format"
        ),
        CheckConstraint(r"aggregate_type ~ '^[a-z][a-z0-9_]{0,31}$'", name="aggregate_type_format"),
        CheckConstraint("btrim(aggregate_id) <> ''", name="aggregate_id_not_blank"),
        CheckConstraint("dataset_version >= 1", name="dataset_version_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_is_object"),
        CheckConstraint("octet_length(payload::text) <= 65536", name="payload_size"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
        # An error code, never a message: nothing from a consumer's response is stored.
        CheckConstraint(r"last_error ~ '^[A-Z][A-Z0-9_]{0,63}$'", name="last_error_format"),
        Index(
            PENDING_INDEX,
            "next_attempt_at",
            "id",
            postgresql_where=text("delivered_at IS NULL"),
        ),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    event_type: Mapped[str] = mapped_column(String(64))
    aggregate_type: Mapped[str] = mapped_column(String(32))
    aggregate_id: Mapped[str] = mapped_column(String(64))
    dataset_version: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


async def enqueue(
    session: AsyncSession,
    *,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: Mapping[str, Any],
    dataset_version: int | None = None,
) -> OutboxEvent:
    """Add an event to the caller's transaction (flushed, not committed)."""
    event = OutboxEvent(
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        dataset_version=dataset_version,
        payload=dict(payload),
    )
    session.add(event)
    await session.flush()
    return event


async def claim_pending(
    session: AsyncSession, *, limit: int, now: datetime
) -> Sequence[OutboxEvent]:
    """Up to ``limit`` undelivered events due at ``now``, oldest due first.

    The rows stay locked until the caller's transaction ends; ``SKIP LOCKED`` lets
    concurrent relays claim disjoint sets instead of waiting for each other.
    """
    rows = await session.scalars(claim_query(limit=limit, now=now))
    return rows.all()


def claim_query(*, limit: int, now: datetime) -> Select[OutboxEvent]:
    """The claim statement, served by the partial ``ix_outbox_event_pending`` index."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    return (
        select(OutboxEvent)
        .where(OutboxEvent.delivered_at.is_(None), OutboxEvent.next_attempt_at <= now)
        .order_by(OutboxEvent.next_attempt_at, OutboxEvent.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )


async def mark_delivered(session: AsyncSession, event_id: uuid.UUID, *, now: datetime) -> bool:
    """Record the delivery; False when the event is unknown or already delivered."""
    result = await session.execute(
        update(OutboxEvent)
        .where(OutboxEvent.id == event_id, OutboxEvent.delivered_at.is_(None))
        .values(delivered_at=now)
        .returning(OutboxEvent.id)
    )
    return result.first() is not None


async def mark_failed(
    session: AsyncSession, event_id: uuid.UUID, *, error_code: str, retry_at: datetime
) -> bool:
    """Count a failed attempt and schedule the next; False when unknown or delivered."""
    if _ERROR_CODE.fullmatch(error_code) is None:
        raise ValueError("error_code must be an UPPER_SNAKE_CASE code")
    result = await session.execute(
        update(OutboxEvent)
        .where(OutboxEvent.id == event_id, OutboxEvent.delivered_at.is_(None))
        .values(attempts=OutboxEvent.attempts + 1, next_attempt_at=retry_at, last_error=error_code)
        .returning(OutboxEvent.id)
    )
    return result.first() is not None
