"""Backfill: sync and reconcile several seasons of one source, one after another (ADR-028).

The seasons come from the provider (``list_seasons`` of a competition) or are given. The
state of each season is the latest ``ingestion_run`` of its ``season:<ref>`` scope, so no
table is added: with ``resume``, a succeeded scope is skipped and a failed one continues
from its committed cursor (the same run). The source is checked before any provider call,
discovery included. The backfill stops at the first failure and keeps what was done.
No Celery here, and no publication: ``ingest approve`` stays a manual step.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import AppError
from futverso.modules.ingestion import queries, scheduled, service
from futverso.modules.ingestion.contract import FootballProvider, ProviderError
from futverso.modules.ingestion.errors import (
    IngestionConflictError,
    IngestionSourceError,
    IngestionValidationError,
)
from futverso.modules.ingestion.models import RunStatus
from futverso.modules.ingestion.scheduled import ScopeSyncResult

MAX_SEASON_REFS = 100

type Action = Literal["synced", "resumed", "skipped"]


@dataclass(frozen=True, slots=True)
class SeasonResult:
    season_ref: str
    action: Action
    result: ScopeSyncResult | None = None

    def as_dict(self) -> dict[str, Any]:
        synced = self.result.as_dict() if self.result else {"run": None, "reconciliation": None}
        return {"season_ref": self.season_ref, "action": self.action, **synced}


@dataclass(slots=True)
class BackfillReport:
    competition_ref: str | None
    seasons: list[SeasonResult] = field(default_factory=list[SeasonResult])
    remaining: list[str] = field(default_factory=list[str])
    requests: int | None = None

    @property
    def complete(self) -> bool:
        return not self.remaining

    def as_dict(self) -> dict[str, Any]:
        return {
            "competition_ref": self.competition_ref,
            "seasons": [season.as_dict() for season in self.seasons],
            "remaining": self.remaining,
            "requests": self.requests,
            "complete": self.complete,
        }


class PageLimitReachedError(IngestionConflictError):
    """A season reached ``max_pages``: its run is ``failed`` and resumes from its cursor."""

    code: ClassVar[str] = "PAGE_LIMIT_REACHED"


class BackfillFailedError(Exception):
    """The backfill stopped at ``failed_season`` (``None``: during discovery) with
    ``error``; ``report`` holds the seasons done before it, which stay committed."""

    def __init__(self, error: AppError, report: BackfillReport, failed_season: str | None) -> None:
        super().__init__(error.code)
        self.error = error
        self.report = report
        self.failed_season = failed_season


def _requests(provider: FootballProvider) -> int | None:
    sent = getattr(provider, "requests_sent", None)
    return sent if isinstance(sent, int) else None


async def plan_seasons(
    provider: FootballProvider, competition_ref: str | None, season_refs: Sequence[str]
) -> list[str]:
    """The seasons to backfill, in order: the competition's (in provider order, filtered
    to ``season_refs`` when given) or ``season_refs`` as given."""
    if len(season_refs) > MAX_SEASON_REFS or len(set(season_refs)) != len(season_refs):
        raise IngestionValidationError("At most 100 distinct season references are allowed.")
    if competition_ref is None:
        if not season_refs:
            raise IngestionValidationError("A competition or a season reference is needed.")
        return list(season_refs)
    try:
        discovered = [season.external_id for season in await provider.list_seasons(competition_ref)]
    except ProviderError as exc:
        raise IngestionSourceError(
            exc.code, exc.detail, retryable=exc.retryable, retry_after_s=exc.retry_after_s
        ) from None
    if not season_refs:
        return discovered
    if not set(season_refs) <= set(discovered):
        raise IngestionValidationError("A season reference is not in the competition.")
    return [ref for ref in discovered if ref in season_refs]


async def backfill(
    session: AsyncSession,
    *,
    provider: FootballProvider,
    source_id: uuid.UUID,
    actor: str,
    competition_ref: str | None = None,
    season_refs: Sequence[str] = (),
    resume: bool = False,
    limit: int | None = None,
    max_pages: int | None = None,
    now: datetime | None = None,
) -> BackfillReport:
    """Syncs then reconciles each season; ``limit`` caps the seasons synced or resumed
    (skipped ones do not count) and lists the rest in ``remaining``. A real source's
    scope fetched within its interval fails with ``FETCH_TOO_SOON`` (ADR-031). Raises
    ``BackfillFailedError`` at the first failure, with the partial report."""
    report = BackfillReport(competition_ref)
    await service.ensure_ingestible(session, source_id, provider=provider)
    try:
        seasons = await plan_seasons(provider, competition_ref, season_refs)
    except AppError as exc:
        report.requests = _requests(provider)
        raise BackfillFailedError(exc, report, None) from None
    done = 0
    for index, season_ref in enumerate(seasons):
        if limit is not None and done >= limit:
            report.remaining = seasons[index:]
            break
        try:
            scope = service.season_scope(season_ref)
            latest = await queries.latest_run(session, source_id, scope)
            status = None if latest is None else RunStatus(latest.status)
            if resume and status == RunStatus.SUCCEEDED:
                report.seasons.append(SeasonResult(season_ref, "skipped"))
                continue
            resume_run_id = latest.id if resume and latest and status == RunStatus.FAILED else None
            result = await scheduled.sync_and_reconcile(
                session, provider=provider, source_id=source_id, season_ref=season_ref,
                actor=actor, resume_run_id=resume_run_id, max_pages=max_pages, now=now,
            )  # fmt: skip
        except AppError as exc:
            report.remaining, report.requests = seasons[index:], _requests(provider)
            raise BackfillFailedError(exc, report, season_ref) from None
        action: Action = "synced" if resume_run_id is None else "resumed"
        report.seasons.append(SeasonResult(season_ref, action, result))
        done += 1
        if result.run.status != RunStatus.SUCCEEDED:  # max_pages: resume it later
            report.remaining, report.requests = seasons[index:], _requests(provider)
            error = PageLimitReachedError("The season reached the page limit; resume it.")
            raise BackfillFailedError(error, report, season_ref)
    report.requests = _requests(provider)
    return report
