"""Reconciliation and quarantine of staged records (ADR-023).

``reconcile`` walks the latest staged record of each external id of a season scope, one
committed transaction per page, under the scope lock a sync takes. Each record gets a
verdict (``new``, ``changed``, ``unchanged``, ``conflict``, ``unresolved`` or ``held``)
and a state (``reconciled`` or ``quarantined``); problems become issues, and issues that
no longer apply are resolved automatically. Nothing is published here: ``ingest approve``
does (ADR-024), and published records are skipped, as are purged ones (ADR-030).

``resolve_issue`` records an operator's decision on one issue; it changes no data, and
the next reconciliation re-evaluates the record.
"""

import json
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import public as catalog
from futverso.modules.ingestion import repository
from futverso.modules.ingestion.contract import RECONCILE_CODES, IssueCode, ProviderMatchDTO
from futverso.modules.ingestion.errors import (
    IngestionValidationError,
    IssueAlreadyResolvedError,
    IssueNotFoundError,
)
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IssueResolution,
    IssueSeverity,
    ReconcileOutcome,
    RunStatus,
    StagingReconciliation,
    StagingRecord,
    ValidationState,
)
from futverso.modules.ingestion.reconciliation import (
    ROLES,
    Context,
    Problem,
    Verdict,
    evaluate,
    mapping_keys,
)
from futverso.modules.ingestion.service import lock_name, scope_lock, season_scope, transaction
from futverso.modules.matches import public as matches
from futverso.modules.provenance.public import MappingEntity, MappingStatus, active_mappings

_READY = frozenset({ReconcileOutcome.NEW, ReconcileOutcome.CHANGED, ReconcileOutcome.UNCHANGED})
AUTO_NOTE = "Resolved by reconciliation: the problem no longer applies."
SUPERSEDED_NOTE = "Resolved by reconciliation: a newer staged record superseded this one."


@dataclass(slots=True)
class ReconcileReport:
    records: int = 0
    outcomes: dict[str, int] = field(default_factory=lambda: {o.value: 0 for o in ReconcileOutcome})
    skipped_blocked: int = 0
    skipped_published: int = 0
    skipped_purged: int = 0
    pending_run: int = 0
    issues_opened: int = 0
    issues_resolved: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


async def _context(
    session: AsyncSession,
    source_id: uuid.UUID,
    dtos: Sequence[ProviderMatchDTO],
    ctx: Context,
) -> None:
    """Prefetches the mappings, then the catalog and match facts they point at."""
    wanted: dict[MappingEntity, set[str]] = {}
    for dto in dtos:
        for role, key in mapping_keys(dto)[0].items():
            wanted.setdefault(ROLES[role][0], set()).add(key)
    ctx.mappings = {
        (entity, key): view
        for entity, keys in wanted.items()
        for key, view in (await active_mappings(session, source_id, entity, sorted(keys))).items()
    }

    def confirmed(entity: MappingEntity) -> set[uuid.UUID]:
        return {
            view.canonical_id
            for (kind, _), view in ctx.mappings.items()
            if kind == entity and view.status == MappingStatus.CONFIRMED
        }

    for stage_id in confirmed(MappingEntity.STAGE) - ctx.stages.keys():
        stage = await catalog.stage_context(session, stage_id)
        if stage is not None:
            ctx.stages[stage_id] = stage
            ctx.rounds[stage_id] = set(
                (await catalog.round_ids_by_sequence(session, stage_id)).values()
            )
            ctx.members[stage_id] = await catalog.stage_member_ids(session, stage_id)
            ctx.indexes[stage_id] = await matches.stage_match_index(session, stage_id)
    for season_id in confirmed(MappingEntity.SEASON) - ctx.participations.keys():
        ctx.participations[season_id] = await catalog.participation_ids_by_club(session, season_id)
    ctx.snapshots = await matches.match_snapshots(session, sorted(confirmed(MappingEntity.MATCH)))


async def derive(
    session: AsyncSession, source_id: uuid.UUID, records: Sequence[StagingRecord], ctx: Context
) -> dict[uuid.UUID, Verdict]:
    """The verdict of each record (reconciliation and approval share it, ADR-024)."""
    held = await repository.held_external_ids(
        session, source_id, [r.id for r in records], [r.external_id for r in records]
    )
    dtos: dict[uuid.UUID, ProviderMatchDTO] = {}
    verdicts: dict[uuid.UUID, Verdict] = {}
    for record in records:
        # A purged record has nothing to evaluate (callers skip it, ADR-030).
        if record.external_id in held or record.normalized_payload is None:
            verdicts[record.id] = Verdict(ReconcileOutcome.HELD)
            continue
        try:
            dtos[record.id] = ProviderMatchDTO.model_validate(record.normalized_payload)
        except ValidationError:
            verdicts[record.id] = Verdict(
                ReconcileOutcome.CONFLICT, (Problem(IssueCode.STAGED_PAYLOAD_INVALID, {}),)
            )
    await _context(session, source_id, list(dtos.values()), ctx)
    for record in records:  # in external-id order, as planned natural keys accumulate
        if record.id in dtos:
            verdicts[record.id] = evaluate(dtos[record.id], ctx)
    return verdicts


def _verdict_row(
    record: StagingRecord, verdict: Verdict, actor: str, now: datetime
) -> dict[str, Any]:
    return {
        "staging_record_id": record.id,
        "outcome": verdict.outcome,
        "match_id": verdict.match_id,
        "planned_slot": verdict.planned_slot,
        "stage_id": verdict.stage_id,
        "expected_version": verdict.expected_version,
        "state_checksum": verdict.state_checksum,
        "reconciled_by": actor,
        "reconciled_at": now,
    }


def _resolve(issue: IngestionIssue, actor: str, now: datetime, note: str) -> None:
    issue.resolution, issue.resolved_by, issue.resolved_at = IssueResolution.RESOLVED, actor, now
    issue.resolution_note = note


async def _apply(
    session: AsyncSession,
    records: Sequence[StagingRecord],
    verdicts: dict[uuid.UUID, Verdict],
    actor: str,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """Persists the verdicts and states, opens new issues and resolves stale ones."""
    ids = [record.id for record in records]
    existing = await repository.verdicts(session, ids)
    issues: dict[uuid.UUID, list[IngestionIssue]] = {}
    for issue in await repository.record_issues(session, ids, RECONCILE_CODES):
        if issue.staging_record_id is not None:
            issues.setdefault(issue.staging_record_id, []).append(issue)
    for issue in await repository.superseded_issues(
        session, records[0].source_id, [r.external_id for r in records], ids, RECONCILE_CODES
    ):
        _resolve(issue, actor, now, SUPERSEDED_NOTE)
        report.issues_resolved += 1
    opened: list[IngestionIssue] = []
    for record in records:
        verdict = verdicts[record.id]
        row = _verdict_row(record, verdict, actor, now)
        current = existing.get(record.id)
        if current is None:
            session.add(StagingReconciliation(**row))
        elif any(getattr(current, k) != v for k, v in row.items() if k != "reconciled_at"):
            for name, value in row.items():
                setattr(current, name, value)
        state = (
            ValidationState.RECONCILED if verdict.outcome in _READY else ValidationState.QUARANTINED
        )
        if record.validation_state != state:
            record.validation_state = state
        if verdict.outcome == ReconcileOutcome.HELD:
            continue  # its issues stay as they are until the duplicate is resolved
        wanted = {(p.code, _canonical(p.details)) for p in verdict.problems}
        known: set[tuple[str, str]] = set()
        for issue in issues.get(record.id, []):
            key = (issue.code, _canonical(issue.details or {}))
            if issue.resolution == IssueResolution.OPEN and key not in wanted:
                _resolve(issue, actor, now, AUTO_NOTE)
                report.issues_resolved += 1
            else:
                known.add(key)
        opened.extend(
            _issue(record, problem)
            for problem in verdict.problems
            if (problem.code, _canonical(problem.details)) not in known
        )
    await session.flush()  # resolutions first: one open issue per record and code
    session.add_all(opened)
    report.issues_opened += len(opened)
    await session.flush()


def _canonical(details: dict[str, Any]) -> str:
    return json.dumps(details, sort_keys=True, default=str)


def _issue(record: StagingRecord, problem: Problem) -> IngestionIssue:
    return IngestionIssue(
        run_id=record.run_id,
        staging_record_id=record.id,
        code=problem.code,
        severity=IssueSeverity.ERROR,
        record_ref=record.external_id,
        details=problem.details,
    )


async def _page(
    session: AsyncSession,
    source_id: uuid.UUID,
    scope: str,
    after: str | None,
    page_size: int,
    ctx: Context,
    actor: str,
    report: ReconcileReport,
) -> str | None:
    """Reconciles one page in one transaction; returns the last external id, if any."""

    async def work() -> str | None:
        rows = await repository.latest_in_scope(session, source_id, scope, after, page_size)
        if not rows:
            return None
        live: list[StagingRecord] = []
        for record, run_status in rows:
            report.records += 1
            if record.validation_state == ValidationState.BLOCKED:
                report.skipped_blocked += 1
            elif record.validation_state == ValidationState.PUBLISHED:
                report.skipped_published += 1
            elif record.normalized_payload_purged_at is not None:
                report.skipped_purged += 1
            elif run_status != RunStatus.SUCCEEDED:
                report.pending_run += 1
            else:
                live.append(record)
        if live:
            verdicts = await derive(session, source_id, live, ctx)
            for record in live:
                report.outcomes[verdicts[record.id].outcome] += 1
            await _apply(session, live, verdicts, actor, ctx.now, report)
        return rows[-1][0].external_id

    return await transaction(session, work)


async def reconcile(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    season_ref: str,
    actor: str,
    now: datetime | None = None,
    page_size: int = 500,
) -> ReconcileReport:
    """Reconciles the season's latest staged records of ``source_id``.

    Records whose latest version is blocked or purged, or whose run has not succeeded,
    are counted and skipped. A sync of the same scope in progress raises
    ``RUN_IN_PROGRESS``. Running it again without changes writes nothing.
    """
    if page_size < 1:
        raise IngestionValidationError("A page holds at least one record.")
    scope = season_scope(season_ref)
    async with scope_lock(session, lock_name(source_id, scope)):
        return await reconcile_scope(session, source_id, scope, actor, now, page_size)


async def reconcile_scope(
    session: AsyncSession,
    source_id: uuid.UUID,
    scope: str,
    actor: str,
    now: datetime | None = None,
    page_size: int = 500,
) -> ReconcileReport:
    """``reconcile`` for a caller that already holds the scope lock (``ingest approve``)."""
    ctx = Context(source_id=source_id, now=now or datetime.now(UTC))
    report = ReconcileReport()
    after: str | None = None
    while True:
        after = await _page(session, source_id, scope, after, page_size, ctx, actor, report)
        if after is None:
            return report


async def resolve_issue(
    session: AsyncSession,
    *,
    issue_id: uuid.UUID,
    resolution: IssueResolution,
    actor: str,
    note: str,
    now: datetime | None = None,
) -> IngestionIssue:
    """Resolves (the cause was fixed) or ignores (acknowledged) one open issue.

    A resolved problem that persists opens a new issue at the next reconciliation; an
    ignored one is not reopened until a new version of the record is staged.
    """
    if resolution == IssueResolution.OPEN:
        raise IngestionValidationError("An issue is resolved or ignored.")
    if not note.strip():
        raise IngestionValidationError("A resolution needs a note.")

    async def work() -> IngestionIssue:
        issue = await repository.lock_issue(session, issue_id)
        if issue is None:
            raise IssueNotFoundError("The issue does not exist.")
        if issue.resolution != IssueResolution.OPEN:
            raise IssueAlreadyResolvedError("The issue is already resolved.")
        issue.resolution, issue.resolved_by = resolution, actor
        issue.resolved_at, issue.resolution_note = now or datetime.now(UTC), note
        await session.flush()
        return issue

    return await transaction(session, work)
