"""Publication of reconciled records: ``ingest approve`` (ADR-024).

``approve`` publishes a season scope's ready records as one ``ingestion`` dataset
release, under the scope lock a sync and a reconciliation take. Before writing it derives
every verdict again from the current data: if any stored verdict is stale it reconciles
the scope and refuses the whole batch (``PLAN_STALE``); what a dry run previewed is what
gets published, never part of it.

Three commits, each all or nothing:

1. the release (``matches.service.publish_release``, the single write path of ADR-008),
   every change naming its source record;
2. the match mappings of the matches it created, confirmed by the approving actor;
3. the records' ``published`` state and version.

An interruption between commits needs no journal: a re-run finds the created matches by
their deterministic ``ing-`` slot (``publish_release`` treats them as an identical
re-import) and the published version through each revision's source record.
"""

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import public as catalog
from futverso.modules.ingestion import repository
from futverso.modules.ingestion.errors import (
    PlanStaleError,
    RunNotInScopeError,
    SourceNotEnabledError,
    UnknownReferenceError,
)
from futverso.modules.ingestion.models import (
    ReconcileOutcome,
    RunStatus,
    StagingReconciliation,
    StagingRecord,
    ValidationState,
)
from futverso.modules.ingestion.providers import REAL_SOURCES
from futverso.modules.ingestion.reconcile import derive, reconcile_scope
from futverso.modules.ingestion.reconciliation import Context, Verdict
from futverso.modules.ingestion.service import lock_name, scope_lock, season_scope, transaction
from futverso.modules.matches import public as matches
from futverso.modules.matches import service as match_service  # ADR-008's write path
from futverso.modules.matches.models import ReleaseCause
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service

_WRITES = frozenset({ReconcileOutcome.NEW, ReconcileOutcome.CHANGED})
_STALE = "The reconciliation is out of date: it was refreshed and nothing was published."
MAPPING_NOTE = "Created by ingestion approval."
PAGE_SIZE = 500


@dataclass(slots=True)
class ApproveReport:
    scope: str
    plan_checksum: str = ""
    plan: dict[str, int] = field(
        default_factory=lambda: {o: 0 for o in ("new", "changed", "unchanged")}
    )
    skipped: dict[str, int] = field(
        default_factory=lambda: {
            k: 0
            for k in (
                "quarantined",
                "blocked",
                "published",
                "purged",
                "pending_run",
                "other_run",
            )
        }
    )
    records: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    release: dict[str, int] | None = None
    mappings_confirmed: int = 0
    records_published: int = 0
    recovered: int = 0
    seasons: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    @property
    def no_op(self) -> bool:
        return self.release is None and self.records_published == 0

    def as_dict(self, limit: int | None = None) -> dict[str, Any]:
        return {
            "scope": self.scope,
            "plan": {
                "checksum": self.plan_checksum,
                **self.plan,
                "skipped": self.skipped,
                "records": self.records[:limit],
            },
            "release": self.release,
            "no_op": self.no_op,
            "mappings_confirmed": self.mappings_confirmed,
            "records_published": self.records_published,
            "recovered": self.recovered,
            "seasons": self.seasons,
        }


@dataclass(frozen=True, slots=True)
class _Record:
    """What approval needs of a staged record: plain values, so a rollback inside
    ``publish_release`` (a no-op release) expires nothing it still reads."""

    id: uuid.UUID
    external_id: str
    source_record_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _Stored:
    outcome: str
    match_id: uuid.UUID | None
    planned_slot: str | None
    stage_id: uuid.UUID | None
    expected_version: int | None
    state_checksum: str | None


@dataclass(frozen=True, slots=True)
class _Item:
    record: _Record
    verdict: Verdict  # re-derived now
    stored: _Stored | None


def _fields(v: Verdict | _Stored) -> tuple[object, ...]:
    return (v.outcome, v.match_id, v.planned_slot, v.stage_id, v.expected_version,
            v.state_checksum)  # fmt: skip


def _stale(item: _Item) -> bool:
    """A verdict that would publish (now or when it was stored) differs from the stored
    one. A stored ``new``/``changed`` that now derives ``unchanged`` was published by an
    interrupted approval: it is recovered, not stale."""
    fresh, stored = item.verdict, item.stored
    stored_writes = stored is not None and stored.outcome in _WRITES
    if fresh.outcome not in _WRITES and not stored_writes:
        return False
    if stored_writes and fresh.outcome == ReconcileOutcome.UNCHANGED:
        return False
    return stored is None or _fields(fresh) != _fields(stored)


def _stored(row: StagingReconciliation | None) -> _Stored | None:
    if row is None:
        return None
    return _Stored(row.outcome, row.match_id, row.planned_slot, row.stage_id,
                   row.expected_version, row.state_checksum)  # fmt: skip


def plan_checksum(items: Sequence[_Item]) -> str:
    """SHA-256 of the canonical plan: what ``--expect-plan`` pins."""
    rows = sorted(
        [it.record.external_id, it.verdict.outcome, str(it.verdict.match_id or ""),
         it.verdict.planned_slot or "", it.verdict.expected_version or 0,
         it.verdict.state_checksum or ""]
        for it in items
    )  # fmt: skip
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


async def _check_source(session: AsyncSession, source_id: uuid.UUID) -> str:
    source = await provenance.source_by_id(session, source_id)
    await session.commit()
    if source is None:
        raise UnknownReferenceError("The source does not exist.")
    if not source.is_synthetic and source.slug not in REAL_SOURCES:  # ADR-031
        raise SourceNotEnabledError("This real source is not enabled for ingestion.")
    return source.slug  # storage and display are checked by ``publish_release``


async def _items(
    session: AsyncSession,
    source_id: uuid.UUID,
    scope: str,
    run_id: uuid.UUID | None,
    ctx: Context,
    report: ApproveReport,
) -> list[_Item]:
    """Every live record of the scope with its verdict derived again (read-only)."""

    async def work() -> list[_Item]:
        live: list[StagingRecord] = []
        after: str | None = None
        while rows := await repository.latest_in_scope(session, source_id, scope, after, PAGE_SIZE):
            after = rows[-1][0].external_id
            for record, run_status in rows:
                state = record.validation_state
                if state == ValidationState.BLOCKED:
                    report.skipped["blocked"] += 1
                elif state == ValidationState.PUBLISHED:
                    report.skipped["published"] += 1
                elif record.normalized_payload_purged_at is not None:
                    report.skipped["purged"] += 1
                elif run_status != RunStatus.SUCCEEDED:
                    report.skipped["pending_run"] += 1
                elif run_id is not None and record.run_id != run_id:
                    report.skipped["other_run"] += 1
                else:
                    live.append(record)
        verdicts = await derive(session, source_id, live, ctx) if live else {}
        stored = await repository.verdicts(session, [r.id for r in live])
        return [
            _Item(_Record(r.id, r.external_id, r.source_record_id), verdicts[r.id],
                  _stored(stored.get(r.id)))
            for r in live
        ]  # fmt: skip

    return await transaction(session, work)


def _change(
    item: _Item, observed_at: datetime
) -> match_service.NewMatch | match_service.MatchUpdate:
    verdict, record = item.verdict, item.record
    if verdict.state is None or verdict.stage_id is None:  # pragma: no cover - by evaluate
        raise RuntimeError("a publishable verdict carries its state")
    if verdict.outcome == ReconcileOutcome.CHANGED:
        if verdict.match_id is None or verdict.expected_version is None:  # pragma: no cover
            raise RuntimeError("a changed verdict names its match")
        return match_service.MatchUpdate(
            match_id=verdict.match_id, expected_version=verdict.expected_version,
            state=verdict.state, observed_at=observed_at, source_record_id=record.source_record_id,
        )  # fmt: skip
    if verdict.home_participation_id is None or verdict.away_participation_id is None:
        raise RuntimeError("a new verdict names its clubs")  # pragma: no cover
    return match_service.NewMatch(
        stage_id=verdict.stage_id, home_participation_id=verdict.home_participation_id,
        away_participation_id=verdict.away_participation_id, state=verdict.state,
        observed_at=observed_at, round_id=verdict.round_id,
        leg=verdict.leg,
        slot=verdict.planned_slot, source_record_id=record.source_record_id,
    )  # fmt: skip


async def _publish(
    session: AsyncSession,
    writes: Sequence[_Item],
    actor: str,
    note: str,
    reconcile_stale: Any,
) -> match_service.PublishResult | None:
    """Commit 1: the release. A concurrent writer since the derivation is ``PLAN_STALE``."""
    if not writes:
        return None
    acquired = await provenance.records_acquired_at(
        session, [it.record.source_record_id for it in writes]
    )
    changes = [_change(it, acquired[it.record.source_record_id]) for it in writes]
    try:
        return await match_service.publish_release(
            session, cause=ReleaseCause.INGESTION, created_by=actor, changes=changes, note=note
        )
    except (match_service.MatchVersionConflictError, match_service.SlotConflictError):
        await reconcile_stale()
        raise PlanStaleError(_STALE) from None


async def _match_ids(session: AsyncSession, items: Sequence[_Item]) -> dict[uuid.UUID, uuid.UUID]:
    """``record id -> match id``: the mapped match, or the one in the planned slot."""
    found: dict[uuid.UUID, uuid.UUID] = {}
    slots: dict[uuid.UUID, dict[str, matches.MatchHead]] = {}
    for it in items:
        verdict = it.verdict
        if verdict.match_id is not None:
            found[it.record.id] = verdict.match_id
            continue
        stage_id, slot = verdict.stage_id, verdict.planned_slot or ""
        if stage_id is not None and stage_id not in slots:
            slots[stage_id] = await matches.match_heads_by_slot(session, stage_id)
        head = slots.get(stage_id, {}).get(slot) if stage_id is not None else None
        if head is not None:  # pragma: no branch - a published new match is in its slot
            found[it.record.id] = head.id
    return found


async def _seasons(session: AsyncSession, items: Sequence[_Item]) -> list[dict[str, Any]]:
    """The structure check of every season the batch touches (report only)."""
    stages = [
        await catalog.stage_context(session, stage_id)
        for stage_id in {it.verdict.stage_id for it in items}
        if stage_id is not None
    ]
    season_ids = {stage.season_id for stage in stages if stage is not None}
    seasons: list[dict[str, Any]] = []
    for season_id in sorted(season_ids, key=str):
        issues = await catalog.check_season_structure(session, season_id)
        seasons.append({
            "season_id": str(season_id),
            "structure_issues": [
                {"code": i.code.value, "stage": i.stage_slug, "detail": i.detail} for i in issues
            ],
        })  # fmt: skip
    await session.commit()
    return seasons


async def approve(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    season_ref: str,
    actor: str,
    run_id: uuid.UUID | None = None,
    expect_plan: str | None = None,
    now: datetime | None = None,
) -> ApproveReport:
    """Publishes the scope's reconciled ``new`` and ``changed`` records (ADR-024).

    Raises:
        PlanStaleError: a stored verdict no longer matches the data (the scope was
            reconciled again), a concurrent writer moved a match, or ``expect_plan``
            differs from the plan. Nothing was published.
        RunInProgressError: a sync, reconciliation or approval of the scope is running.
        RunNotInScopeError: ``run_id`` is not a run of this source and scope.
        SourceNotEnabledError, UnknownReferenceError: as for a sync.
        SourceUsageNotPermittedError: the source may not be published (licence gate).
    """
    scope = season_scope(season_ref)
    slug = await _check_source(session, source_id)
    if run_id is not None:
        run = await repository.lock_run(session, run_id)
        await session.commit()
        if run is None or (run.source_id, run.scope) != (source_id, scope):
            raise RunNotInScopeError("The run is not a run of this source and scope.")
    now = now or datetime.now(UTC)
    report = ApproveReport(scope=scope)

    async def reconcile_stale() -> None:
        await reconcile_scope(session, source_id, scope, actor, now)

    async with scope_lock(session, lock_name(source_id, scope)):
        items = await _items(session, source_id, scope, run_id, Context(source_id, now), report)
        stale = any(_stale(it) for it in items)
        writes = [it for it in items if it.verdict.outcome in _WRITES]
        targets = [it.verdict.match_id for it in writes if it.verdict.match_id is not None]
        if stale or len(set(targets)) != len(targets):
            await reconcile_stale()
            raise PlanStaleError(_STALE)
        for it in items:
            outcome = it.verdict.outcome
            if outcome in report.plan:
                report.plan[outcome] += 1
            elif outcome in {ReconcileOutcome.CONFLICT, ReconcileOutcome.UNRESOLVED,
                             ReconcileOutcome.HELD}:  # fmt: skip
                report.skipped["quarantined"] += 1
        report.plan_checksum = plan_checksum(writes)
        report.records = [
            {"external_id": it.record.external_id, "outcome": it.verdict.outcome.value,
             "match_id": None if it.verdict.match_id is None else str(it.verdict.match_id),
             "planned_slot": it.verdict.planned_slot}
            for it in writes
        ]  # fmt: skip
        if expect_plan is not None and expect_plan != report.plan_checksum:
            raise PlanStaleError("The plan differs from the expected one: nothing was published.")

        note = f"ingest approve {slug} {scope}"
        result = await _publish(session, writes, actor, note, reconcile_stale)
        if result is not None and result.release is not None:
            report.release = {
                "dataset_version": result.release.version,
                "revisions_written": result.revisions_written,
                "matches_created": sum(1 for it in writes if it.verdict.match_id is None),
            }
        ready = [it for it in items if it.verdict.outcome in _WRITES or _recovered(it)]
        match_ids = await _match_ids(session, ready)
        await session.commit()
        created = [
            provenance_service.IngestedMatchMapping(
                it.record.external_id, match_ids[it.record.id], it.record.source_record_id
            )
            for it in ready
            if it.verdict.outcome == ReconcileOutcome.NEW and it.record.id in match_ids
        ]
        if created:  # commit 2
            report.mappings_confirmed = await provenance_service.confirm_ingested_match_mappings(
                session, source_id=source_id, items=created, actor=actor, note=MAPPING_NOTE,
                now=now,
            )  # fmt: skip
        report.records_published = await _mark_published(session, ready, match_ids)  # commit 3
        written = result.revisions_written if result is not None else 0
        report.recovered = report.records_published - written
        report.seasons = await _seasons(session, items)
    return report


def _recovered(item: _Item) -> bool:
    stored = item.stored
    return (
        item.verdict.outcome == ReconcileOutcome.UNCHANGED
        and stored is not None
        and stored.outcome in _WRITES
    )


async def _mark_published(
    session: AsyncSession, items: Sequence[_Item], match_ids: dict[uuid.UUID, uuid.UUID]
) -> int:
    """Commit 3: each record whose match has a revision observed in it is published at
    that revision's version (this also repairs an interrupted approval)."""

    async def work() -> int:
        pairs = {
            it.record.id: (match_ids[it.record.id], it.record.source_record_id)
            for it in items
            if it.record.id in match_ids
        }
        versions = await matches.revision_versions_by_record(session, list(pairs.values()))
        published = {
            record_id: versions[pair] for record_id, pair in pairs.items() if pair in versions
        }
        await repository.mark_published(session, published)
        return len(published)

    return await transaction(session, work)
