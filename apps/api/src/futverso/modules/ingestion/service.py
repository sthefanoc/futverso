"""The ingestion run service: fetch, validate, record and stage, page by page (ADR-022).

Each page takes two commits: the raw rows become ``source_record`` observations through
provenance (idempotent by checksum), then the normalised rows, issues, counters and the
cursor commit together. The cursor therefore moves only once a page is fully staged, and
a resumed run continues from the last committed page. Nothing is published here.

A source is ingested only when approved with storage, by a provider of its own kind:
synthetic providers for synthetic sources, and for a real source the provider of its
``providers.REAL_SOURCES`` entry, at most once per scope and interval (ADR-031, which
amends the synthetic-only rule of ADR-022).
"""

import contextlib
import re
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from futverso.core.errors import AppError
from futverso.modules.ingestion import repository
from futverso.modules.ingestion.contract import (
    FootballProvider,
    IssueCode,
    Page,
    ProviderError,
    StagedItem,
)
from futverso.modules.ingestion.errors import (
    CONSTRAINT_ERRORS,
    FetchTooSoonError,
    IngestionConflictError,
    IngestionSourceError,
    IngestionValidationError,
    ProviderSourceMismatchError,
    RunInProgressError,
    RunNotResumableError,
    SourceNotEnabledError,
    UnknownReferenceError,
)
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    IssueSeverity,
    RecordType,
    RunStatus,
    StagingRecord,
    ValidationState,
)
from futverso.modules.ingestion.providers import REAL_SOURCES
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.errors import SourceUsageNotPermittedError

MAX_ISSUES = 1000
_SCOPE = re.compile(r"[a-z][a-z0-9_]*:[A-Za-z0-9][A-Za-z0-9._:/-]{0,110}")
_LOCK = "SELECT pg_try_advisory_lock(hashtextextended(:lock_name, 0))"
_UNLOCK = "SELECT pg_advisory_unlock(hashtextextended(:lock_name, 0))"
_INVALID = "The ingestion data does not satisfy the ingestion rules."


@dataclass(frozen=True, slots=True)
class RunReport:
    run_id: uuid.UUID
    status: RunStatus
    pages_done: int
    records_seen: int
    records_staged: int
    records_unchanged: int
    records_rejected: int
    error_code: str | None
    has_cursor: bool

    def as_dict(self) -> dict[str, object]:
        return {**asdict(self), "run_id": str(self.run_id), "status": self.status.value}


class _RunFailedError(Exception):
    """Ends the run as ``failed`` with ``code`` and re-raises ``error``."""

    def __init__(self, code: str, error: Exception) -> None:
        super().__init__(code)
        self.code = code
        self.error = error


def _domain_error(exc: IntegrityError) -> AppError | None:
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint in CONSTRAINT_ERRORS:
        known = CONSTRAINT_ERRORS[constraint]
        return type(known)(known.detail)
    if isinstance(constraint, str) and constraint.startswith("ck_"):
        return IngestionValidationError(_INVALID)
    return None


def season_scope(season_ref: str) -> str:
    scope = f"season:{season_ref}"
    if _SCOPE.fullmatch(scope) is None:
        raise IngestionValidationError("The season reference is not a valid scope.")
    return scope


def lock_name(source_id: uuid.UUID, scope: str) -> str:
    """The advisory lock a sync and a reconciliation of one scope share."""
    return f"futverso.ingestion:{source_id}:{scope}"


async def transaction[T](session: AsyncSession, work: Callable[[], Awaitable[T]]) -> T:
    try:
        result = await work()
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        error = _domain_error(exc)
        if error is None:
            raise
        raise error from None
    except DataError:
        await session.rollback()
        raise IngestionValidationError(_INVALID) from None
    except BaseException:
        await session.rollback()
        raise
    return result


@contextlib.asynccontextmanager
async def scope_lock(session: AsyncSession, lock_name: str) -> AsyncGenerator[None]:
    """A session-level advisory lock on a dedicated connection, held for the whole run.

    The run's own session commits page by page and may change pooled connections, so the
    lock lives on a connection of its own. ``try``: a second run fails fast. A session
    bound to a connection (the admin CLI, ADR-021) takes the lock from that connection's
    engine.
    """
    bind = session.bind
    engine = bind.engine if isinstance(bind, AsyncConnection) else bind
    if not isinstance(engine, AsyncEngine):
        raise TypeError("ingestion runs need a session bound to an engine or a connection")
    async with engine.connect() as connection:
        acquired = await connection.scalar(text(_LOCK), {"lock_name": lock_name})
        await connection.commit()
        if not acquired:
            raise RunInProgressError("A run of this source and scope is already in progress.")
        try:
            yield
        finally:
            with contextlib.suppress(SQLAlchemyError):  # also released with the connection
                await connection.execute(text(_UNLOCK), {"lock_name": lock_name})
                await connection.commit()


async def ensure_ingestible(
    session: AsyncSession, source_id: uuid.UUID, *, provider: FootballProvider
) -> None:
    """Refuses a source that cannot be ingested, before any provider call: an unknown
    source, a provider of another source or of the other kind (synthetic or real), a real
    source with no ``REAL_SOURCES`` entry, or a licence without storage. ``sync`` and the
    backfill call it."""
    source = await provenance.source_by_id(session, source_id)
    await session.commit()  # ends the read; unlike a rollback, keeps the caller's objects
    if source is None:
        raise UnknownReferenceError("The source does not exist.")
    if provider.source_slug != source.slug:
        raise ProviderSourceMismatchError("The provider does not belong to this source.")
    if not source.is_synthetic and source.slug not in REAL_SOURCES:
        raise SourceNotEnabledError("This real source is not enabled for ingestion.")
    if provider.synthetic != source.is_synthetic:
        raise ProviderSourceMismatchError("The provider does not belong to this source.")
    if not (source.licence_status == provenance.LicenceStatus.APPROVED and source.allows_storage):
        raise SourceUsageNotPermittedError("The source's licence does not allow storage.")


async def ensure_fetch_allowed(
    session: AsyncSession,
    source_id: uuid.UUID,
    scope: str,
    *,
    now: datetime,
    interval: timedelta,
) -> None:
    """``FETCH_TOO_SOON`` if any run of the scope started after ``now - interval``, failed
    runs included (decision N8): a real file is fetched at most once per interval."""
    latest = await session.scalar(
        select(func.max(IngestionRun.started_at)).where(
            IngestionRun.source_id == source_id, IngestionRun.scope == scope
        )
    )
    await session.commit()
    if latest is not None and latest > now - interval:
        raise FetchTooSoonError("This scope was fetched too recently; try again later.")


async def _open_run(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    scope: str,
    actor: str,
    resume_run_id: uuid.UUID | None,
    now: datetime,
) -> IngestionRun:
    """Fails stale ``running`` runs (their holder died: the lock was free), then starts
    a run or resumes a failed one."""

    async def work() -> IngestionRun:
        for stale in await repository.running_runs(session, source_id, scope):
            stale.status, stale.error_code, stale.ended_at = RunStatus.FAILED, "INTERRUPTED", now
        await session.flush()
        if resume_run_id is None:
            run = IngestionRun(source_id=source_id, scope=scope, created_by=actor, started_at=now)
            session.add(run)
        else:
            run = await repository.lock_run(session, resume_run_id)
            if run is None or (run.source_id, run.scope, run.status) != (
                source_id,
                scope,
                RunStatus.FAILED,
            ):
                raise RunNotResumableError("Only a failed run of this source and scope resumes.")
            run.status, run.error_code, run.ended_at = RunStatus.RUNNING, None, None
        await session.flush()
        return run

    return await transaction(session, work)


async def _own_run(session: AsyncSession, run_id: uuid.UUID) -> IngestionRun:
    run = await repository.lock_run(session, run_id)
    if run is None:  # pragma: no cover - created or resumed by this call, never deleted
        raise RuntimeError("the run vanished")
    return run


async def _stage_page(
    session: AsyncSession,
    run_id: uuid.UUID,
    page: Page[StagedItem],
    record_ids: list[uuid.UUID],
    seen_in_run: dict[str, tuple[str, uuid.UUID | None]],
    max_issues: int,
) -> IngestionRun:
    """Stages a page, writes its issues and moves the cursor, in one transaction."""

    async def work() -> IngestionRun:
        run = await _own_run(session, run_id)
        latest = await repository.latest_staged(
            session, run.source_id, [item.match.external_id for item in page.items]
        )
        issues: list[IngestionIssue] = []
        staged = unchanged = rejected = 0
        for item, record_id in zip(page.items, record_ids, strict=True):
            external_id = item.match.external_id
            checksum = provenance.payload_checksum(item.match.model_dump(mode="json"))
            previous = latest.get(external_id)
            earlier = seen_in_run.get(external_id)
            if earlier is None and previous is not None and previous.run_id == run.id:
                earlier = (previous.checksum, previous.id)  # staged before a resume
            if earlier is not None:
                if earlier[0] == checksum:
                    unchanged += 1
                    continue
                if earlier[1] is not None:
                    await repository.block(session, earlier[1])
                issues.append(_issue(run, IssueCode.CONFLICTING_DUPLICATE, external_id, earlier[1]))
                rejected += 1
                continue
            # Reconciled or quarantined records are still the latest observation (ADR-023);
            # a blocked one (a conflicting duplicate) or a purged one (ADR-030) is staged
            # again.
            if (
                previous is not None
                and previous.checksum == checksum
                and previous.validation_state != ValidationState.BLOCKED
                and previous.normalized_payload_purged_at is None
            ):
                seen_in_run[external_id] = (checksum, None)
                unchanged += 1
                continue
            record = StagingRecord(
                run_id=run.id,
                source_id=run.source_id,
                record_type=RecordType.MATCH,
                external_id=external_id,
                source_record_id=record_id,
                checksum=checksum,
                normalized_payload=item.match.model_dump(mode="json"),
            )
            session.add(record)
            await session.flush()
            seen_in_run[external_id] = (checksum, record.id)
            staged += 1
        for row in page.rejected:
            details = {"fields": [{"loc": f.loc, "type": f.type} for f in row.fields]}
            issues.append(_issue(run, row.code, row.record_ref, None, details))
            rejected += 1
        existing = await session.scalar(
            select(func.count()).select_from(IngestionIssue).where(IngestionIssue.run_id == run.id)
        )
        if (existing or 0) + len(issues) > max_issues:
            raise _RunFailedError(
                "TOO_MANY_ISSUES", IngestionConflictError("The run found too many issues.")
            )
        session.add_all(issues)
        run.records_seen += staged + unchanged + rejected
        run.records_staged += staged
        run.records_unchanged += unchanged
        run.records_rejected += rejected
        run.pages_done += 1
        run.cursor = page.next_cursor
        await session.flush()
        return run

    return await transaction(session, work)


def _issue(
    run: IngestionRun,
    code: IssueCode,
    record_ref: str,
    staging_record_id: uuid.UUID | None,
    details: dict[str, Any] | None = None,
) -> IngestionIssue:
    return IngestionIssue(
        run_id=run.id,
        staging_record_id=staging_record_id,
        code=code,
        severity=IssueSeverity.ERROR,
        record_ref=record_ref,
        details=details,
    )


async def _finish(
    session: AsyncSession, run_id: uuid.UUID, now: datetime, error_code: str | None
) -> IngestionRun:
    async def work() -> IngestionRun:
        run = await _own_run(session, run_id)
        run.status = RunStatus.SUCCEEDED if error_code is None else RunStatus.FAILED
        run.error_code, run.ended_at = error_code, now
        await session.flush()
        return run

    return await transaction(session, work)


def _report(run: IngestionRun) -> RunReport:
    return RunReport(
        run_id=run.id,
        status=RunStatus(run.status),
        pages_done=run.pages_done,
        records_seen=run.records_seen,
        records_staged=run.records_staged,
        records_unchanged=run.records_unchanged,
        records_rejected=run.records_rejected,
        error_code=run.error_code,
        has_cursor=run.cursor is not None,
    )


async def _run_pages(
    session: AsyncSession,
    provider: FootballProvider,
    run: IngestionRun,
    season_ref: str,
    *,
    max_pages: int | None,
    max_issues: int,
    now: datetime,
) -> str | None:
    """Pages until the provider is done (``None``) or ``max_pages`` is reached."""
    cursor, pages = run.cursor, 0
    seen_in_run: dict[str, tuple[str, uuid.UUID | None]] = {}
    while max_pages is None or pages < max_pages:
        page = await provider.fetch_matches(season_ref, cursor, None)
        records = []
        if page.items:
            records = await provenance_service.record_observations(
                session,
                source_id=run.source_id,
                acquired_at=now,
                observations=[
                    provenance_service.Observation(
                        record_type=RecordType.MATCH,
                        external_id=item.match.external_id,
                        payload=dict(item.raw.payload),
                        reference_uri=item.raw.reference_uri,
                    )
                    for item in page.items
                ],
                now=now,
            )
        record_ids = [record.id for record in records]
        run = await _stage_page(session, run.id, page, record_ids, seen_in_run, max_issues)
        cursor, pages = run.cursor, pages + 1
        if cursor is None:
            return None
    return "PAGE_LIMIT_REACHED"


async def sync(
    session: AsyncSession,
    *,
    provider: FootballProvider,
    source_id: uuid.UUID,
    season_ref: str,
    actor: str,
    resume_run_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    max_issues: int = MAX_ISSUES,
    now: datetime | None = None,
) -> RunReport:
    """Stages one season of ``provider`` into ``source_id``; returns the run's report.

    Refusals (unknown or not enabled source, licence, provider mismatch, a run in
    progress, a real scope fetched too recently) write nothing. A provider failure ends
    the run ``failed`` with its code and raises ``IngestionSourceError``; ``max_pages``
    ends it ``failed`` with ``PAGE_LIMIT_REACHED``. A failed run resumes with ``resume_run_id``.
    """
    started = now or datetime.now(UTC)
    scope = season_scope(season_ref)
    if max_pages is not None and max_pages < 1:
        raise IngestionValidationError("A run fetches at least one page.")
    await ensure_ingestible(session, source_id, provider=provider)
    target = None if provider.synthetic else REAL_SOURCES.get(provider.source_slug)
    async with scope_lock(session, lock_name(source_id, scope)):
        if target is not None:  # under the lock: two runs cannot both pass the check
            await ensure_fetch_allowed(
                session, source_id, scope, now=started, interval=target.min_fetch_interval
            )
        run = await _open_run(
            session,
            source_id=source_id,
            scope=scope,
            actor=actor,
            resume_run_id=resume_run_id,
            now=started,
        )
        run_id = run.id
        try:
            code = await _run_pages(
                session, provider, run, season_ref, max_pages=max_pages,
                max_issues=max_issues, now=started,
            )  # fmt: skip
        except ProviderError as exc:
            await _fail(session, run_id, started, exc.code)
            raise IngestionSourceError(
                exc.code, exc.detail, retryable=exc.retryable, retry_after_s=exc.retry_after_s
            ) from None
        except _RunFailedError as exc:
            await _fail(session, run_id, started, exc.code)
            raise exc.error from None
        except AppError as exc:
            await _fail(session, run_id, started, exc.code)
            raise
        except BaseException:
            await _fail(session, run_id, started, "INTERNAL_ERROR")
            raise
        return _report(await _finish(session, run_id, started, code))


async def _fail(session: AsyncSession, run_id: uuid.UUID, now: datetime, code: str) -> None:
    await session.rollback()
    with contextlib.suppress(SQLAlchemyError):
        await _finish(session, run_id, now, code)
