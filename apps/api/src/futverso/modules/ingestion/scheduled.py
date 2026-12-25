"""Sync then reconcile one scope of a synthetic source: the admin CLI's ``ingest sync``
and the scheduled worker task share this one path (ADR-027).

No Celery here, and no publication: the result is staged and reconciled, and
``ingest approve`` stays a manual step.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.config import Settings
from futverso.modules.ingestion import reconcile as reconciliation
from futverso.modules.ingestion import service
from futverso.modules.ingestion.contract import FootballProvider
from futverso.modules.ingestion.errors import UnknownSourceError
from futverso.modules.ingestion.feeds import feed_root, resolve_feed
from futverso.modules.ingestion.models import RunStatus
from futverso.modules.ingestion.reconcile import ReconcileReport
from futverso.modules.ingestion.service import RunReport
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import public as provenance

SYNC_JOB = "ingestion.sync"


class ProviderFactory(Protocol):
    def __call__(self, path: Path, /, *, source_slug: str) -> FootballProvider: ...


@dataclass(frozen=True, slots=True)
class ScopeSyncResult:
    run: RunReport
    reconciliation: ReconcileReport | None

    def as_dict(self) -> dict[str, Any]:
        report = self.reconciliation
        return {
            "run": self.run.as_dict(),
            "reconciliation": None if report is None else report.as_dict(),
        }


def sync_job_key(source: str, season_ref: str) -> str:
    """The ``job_run.job_key`` of a scope's scheduled syncs (the slug: an unknown source
    can still be recorded)."""
    return f"{SYNC_JOB}:{source}:{service.season_scope(season_ref)}"


async def source_id_for(session: AsyncSession, source: str) -> uuid.UUID:
    found = await provenance.source_by_slug(session, source)
    if found is None:
        raise UnknownSourceError("The source does not exist.")
    return found.id


async def sync_scope(
    session: AsyncSession,
    *,
    settings: Settings,
    source: str,
    season_ref: str,
    file: str,
    actor: str,
    resume_run_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    provider_factory: ProviderFactory = SyntheticCsvProvider,
) -> ScopeSyncResult:
    """Stages ``file`` for the scope, then reconciles it if the run succeeded.

    Refusals raise before anything is written: ``FILE_NOT_ALLOWED`` (checked before any
    query), ``UNKNOWN_SOURCE`` and the service's own (synthetic-only, licence, a run in
    progress). A provider failure raises ``IngestionSourceError`` with its ``retryable``
    flag; the run is then ``failed``.
    """
    feed = resolve_feed(file, feed_root(settings))
    source_id = await source_id_for(session, source)
    return await sync_and_reconcile(
        session, provider=provider_factory(feed, source_slug=source), source_id=source_id,
        season_ref=season_ref, actor=actor, resume_run_id=resume_run_id, max_pages=max_pages,
    )  # fmt: skip


async def sync_and_reconcile(
    session: AsyncSession,
    *,
    provider: FootballProvider,
    source_id: uuid.UUID,
    season_ref: str,
    actor: str,
    resume_run_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    now: datetime | None = None,
) -> ScopeSyncResult:
    """Stages the scope from any provider, then reconciles it if the run succeeded (the
    provider-generic core of ``sync_scope`` and of the backfill, ADR-028)."""
    run = await service.sync(
        session, provider=provider, source_id=source_id, season_ref=season_ref, actor=actor,
        resume_run_id=resume_run_id, max_pages=max_pages, now=now,
    )  # fmt: skip
    report = None
    if run.status == RunStatus.SUCCEEDED:
        report = await reconciliation.reconcile(
            session, source_id=source_id, season_ref=season_ref, actor=actor, now=now
        )
    return ScopeSyncResult(run, report)
