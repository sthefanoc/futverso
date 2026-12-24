"""Match write service: one transactional entry point, ``publish_release`` (ADR-008).

Not exposed over HTTP (the public API is read-only); ingestion (Stage 03) and the admin
CLI (02.5) call it. Every accepted change becomes a new immutable revision or point
adjustment (ADR-019) in one new dataset release, announced by one outbox event in the
same transaction (ADR-020); nothing is updated in place except the match projection.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core import events
from futverso.core.errors import AppError
from futverso.modules.catalog import public
from futverso.modules.catalog.public import StageContext
from futverso.modules.matches import repository
from futverso.modules.matches.errors import (
    CONSTRAINT_ERRORS,
    InvalidAdjustmentError,
    MatchValidationError,
    MatchVersionConflictError,
    SlotConflictError,
    UnknownReferenceError,
)
from futverso.modules.matches.models import (
    AdjustmentAction,
    DatasetRelease,
    Match,
    MatchRevision,
    MatchStatus,
    PointAdjustment,
    ReleaseCause,
    TimePrecision,
)
from futverso.modules.matches.rules import (
    MatchState,
    Score,
    check_kickoff,
    check_leg,
    check_score,
    check_transition,
    state_checksum,
)
from futverso.modules.provenance import public as provenance

_INVALID = "The match data does not satisfy the match rules."
# Slots of matches created by ingestion (ADR-024): only an ``ingestion`` release uses them.
INGESTION_SLOT_PREFIX = "ing-"
_INVALID_ADJUSTMENT = "The adjustment does not satisfy the adjustment rules."
MAX_ADJUSTMENT_POINTS = 99


@dataclass(frozen=True, slots=True)
class NewMatch:
    """A fixture to create, with its first observed state."""

    stage_id: uuid.UUID
    home_participation_id: uuid.UUID
    away_participation_id: uuid.UUID
    state: MatchState
    observed_at: datetime
    round_id: uuid.UUID | None = None
    leg: int | None = None
    slot: str | None = None
    source_record_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class MatchUpdate:
    """A new observed state of an existing match, read at ``expected_version``."""

    match_id: uuid.UUID
    expected_version: int
    state: MatchState
    observed_at: datetime
    source_record_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class NewAdjustment:
    """A points deduction (negative) or award (positive) to a stage member (ADR-019).

    ``slot`` is a stable key for idempotent re-imports of the same decision.
    """

    stage_id: uuid.UUID
    participation_id: uuid.UUID
    points: int
    reason: str
    effective_on: date
    effective_round_id: uuid.UUID | None = None
    decision_uri: str | None = None
    slot: str | None = None
    source_record_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class AdjustmentAmendment:
    """Replaces an adjustment in effect with new points (same stage member)."""

    supersedes_id: uuid.UUID
    points: int
    reason: str
    effective_on: date
    effective_round_id: uuid.UUID | None = None
    decision_uri: str | None = None
    source_record_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class AdjustmentRevocation:
    """Withdraws an adjustment in effect (for example, a penalty overturned on appeal)."""

    supersedes_id: uuid.UUID
    reason: str
    effective_on: date
    decision_uri: str | None = None
    source_record_id: uuid.UUID | None = None


type AdjustmentChange = NewAdjustment | AdjustmentAmendment | AdjustmentRevocation


@dataclass(frozen=True, slots=True)
class PublishResult:
    """``release`` is None when every change was a no-op (nothing was written)."""

    release: DatasetRelease | None
    match_ids: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    revisions_written: int = 0
    adjustment_ids: list[uuid.UUID] = field(default_factory=list[uuid.UUID])


def revision_state(revision: MatchRevision) -> MatchState:
    def score(home: int | None, away: int | None) -> Score | None:
        return None if home is None or away is None else Score(home, away)

    return MatchState(
        status=MatchStatus(revision.status),
        time_precision=TimePrecision(revision.time_precision),
        scheduled_at=revision.scheduled_at,
        local_date=revision.local_date,
        venue_id=revision.venue_id,
        neutral_venue=revision.neutral_venue,
        regular=score(revision.home_goals, revision.away_goals),
        extra_time=score(revision.home_extra_time_goals, revision.away_extra_time_goals),
        penalties=score(revision.home_penalties, revision.away_penalties),
        counted=revision.counted,
        note=revision.note,
    )


def _revision(
    match_id: uuid.UUID,
    version: int,
    dataset_version: int,
    state: MatchState,
    observed_at: datetime,
    checksum: str,
    source_record_id: uuid.UUID | None,
    revision_id: uuid.UUID | None = None,
) -> MatchRevision:
    def side(score: Score | None, home: bool) -> int | None:
        return None if score is None else (score.home if home else score.away)

    return MatchRevision(
        id=revision_id or uuid.uuid4(),
        match_id=match_id,
        version=version,
        dataset_version=dataset_version,
        status=state.status,
        time_precision=state.time_precision,
        scheduled_at=state.scheduled_at,
        local_date=state.local_date,
        venue_id=state.venue_id,
        neutral_venue=state.neutral_venue,
        home_goals=side(state.regular, home=True),
        away_goals=side(state.regular, home=False),
        home_extra_time_goals=side(state.extra_time, home=True),
        away_extra_time_goals=side(state.extra_time, home=False),
        home_penalties=side(state.penalties, home=True),
        away_penalties=side(state.penalties, home=False),
        counted=state.counted,
        observed_at=observed_at,
        checksum=checksum,
        note=state.note,
        source_record_id=source_record_id,
    )


def _project(match: Match, revision: MatchRevision) -> None:
    match.current_revision_id = revision.id
    match.current_version = revision.version
    match.status = revision.status
    match.time_precision = revision.time_precision
    match.local_date = revision.local_date
    match.scheduled_at = revision.scheduled_at


def _domain_error(exc: IntegrityError) -> AppError | None:
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint in CONSTRAINT_ERRORS:
        known = CONSTRAINT_ERRORS[constraint]
        return type(known)(known.detail)
    if isinstance(constraint, str) and constraint.startswith("ck_point_adjustment_"):
        return InvalidAdjustmentError(_INVALID_ADJUSTMENT)
    if isinstance(constraint, str) and constraint.startswith("ck_"):
        return MatchValidationError(_INVALID)
    return None


async def _stage(session: AsyncSession, stage_id: uuid.UUID) -> StageContext:
    context = await public.stage_context(session, stage_id)
    if context is None:
        raise UnknownReferenceError("The stage does not exist.")
    return context


@dataclass(frozen=True, slots=True)
class _PendingNew:
    """A validated new fixture waiting for its release version."""

    change: NewMatch
    season_id: uuid.UUID
    checksum: str


@dataclass(frozen=True, slots=True)
class _PendingUpdate:
    """A validated new state of a locked match waiting for its release version."""

    change: MatchUpdate
    match: Match
    checksum: str


@dataclass(frozen=True, slots=True)
class _PendingAdjustment:
    """A validated adjustment row waiting for its release version."""

    stage_id: uuid.UUID
    participation_id: uuid.UUID
    change: AdjustmentChange


_Pending = _PendingNew | _PendingUpdate


async def _plan_new(session: AsyncSession, change: NewMatch, checksum: str) -> _Pending | None:
    context = await _stage(session, change.stage_id)
    check_leg(context, change.leg)
    check_score(change.state, context, change.leg)
    if change.slot is not None:
        existing = await repository.get_match_by_slot(session, change.stage_id, change.slot)
        if existing is not None:
            current = await repository.get_revisions(session, [existing.current_revision_id])
            same_identity = (
                existing.home_participation_id == change.home_participation_id
                and existing.away_participation_id == change.away_participation_id
                and existing.round_id == change.round_id
                and existing.leg == change.leg
            )
            if same_identity and current[existing.current_revision_id].checksum == checksum:
                return None  # re-import of an identical fixture
            raise SlotConflictError("The stage already has a different match in this slot.")
    return _PendingNew(change=change, season_id=context.season_id, checksum=checksum)


async def _plan_update(
    session: AsyncSession,
    change: MatchUpdate,
    match: Match,
    previous: MatchRevision,
    checksum: str,
    *,
    correction: bool,
) -> _Pending | None:
    if match.current_version != change.expected_version:
        raise MatchVersionConflictError("The match was revised since it was read.")
    if previous.checksum == checksum:
        return None  # the same observed state: no new revision
    check_transition(revision_state(previous), change.state, correction=correction)
    check_score(change.state, await _stage(session, match.stage_id), match.leg)
    return _PendingUpdate(change=change, match=match, checksum=checksum)


async def publish_release(
    session: AsyncSession,
    *,
    cause: ReleaseCause,
    created_by: str,
    changes: Sequence[NewMatch | MatchUpdate] = (),
    adjustments: Sequence[AdjustmentChange] = (),
    note: str | None = None,
) -> PublishResult:
    """Publish ``changes`` and ``adjustments`` as one dataset release, all or nothing.

    No-op changes (the same material state as the current revision, or an identical
    fixture or root adjustment in an existing slot) are dropped; when nothing is left no
    release and no event is created. Only a ``correction`` may leave the status graph or
    change a published result. Every release enqueues exactly one ``data.changed`` outbox
    event in the same transaction (ADR-020).

    Adjustments (ADR-019): an amendment or revocation supersedes one ``apply`` row that
    nothing supersedes yet, published in an earlier release.

    Licence gate (ADR-018): a change may name the ``source_record_id`` it was observed in,
    and every ``ingestion`` change must. The record's source must be approved for storage
    and display; it stays share-locked until the release commits, so a concurrent licence
    review waits (or, if it committed first, is seen).

    Raises:
        MatchValidationError (and subclasses): a rule or database CHECK is violated.
        InvalidAdjustmentError: an adjustment rule is violated.
        MatchVersionConflictError: a match moved on since ``expected_version``, or the
            superseded adjustment is already superseded.
        SlotConflictError: the slot holds a different match or adjustment.
        UnknownReferenceError: a stage, match, adjustment or source record does not exist.
        SourceUsageNotPermittedError: a record's source may not be published.
    """
    updates = [change for change in changes if isinstance(change, MatchUpdate)]
    if len({change.match_id for change in updates}) != len(updates):
        raise MatchValidationError("A match may change only once per release.")
    for change in changes:
        check_kickoff(change.state, change.observed_at)
    for adjustment in adjustments:
        _check_adjustment(adjustment)
    superseded = [item.supersedes_id for item in adjustments if not isinstance(item, NewAdjustment)]
    if len(set(superseded)) != len(superseded):
        raise MatchVersionConflictError("An adjustment may be superseded only once.")
    if cause == ReleaseCause.INGESTION and any(
        item.source_record_id is None for item in (*changes, *adjustments)
    ):
        raise MatchValidationError("An ingested change needs its source record.")
    if cause != ReleaseCause.INGESTION and any(
        isinstance(change, NewMatch)
        and change.slot is not None
        and change.slot.startswith(INGESTION_SLOT_PREFIX)
        for change in changes
    ):
        raise MatchValidationError("Ingestion slots are reserved for ingestion releases.")
    try:
        return await _publish(session, cause, created_by, note, changes, updates, adjustments)
    except IntegrityError as exc:
        await session.rollback()
        error = _domain_error(exc)
        if error is None:
            raise
        raise error from None
    except DataError:
        await session.rollback()
        raise MatchValidationError(_INVALID) from None
    except BaseException:
        await session.rollback()
        raise


async def _publish(
    session: AsyncSession,
    cause: ReleaseCause,
    created_by: str,
    note: str | None,
    changes: Sequence[NewMatch | MatchUpdate],
    updates: list[MatchUpdate],
    adjustments: Sequence[AdjustmentChange],
) -> PublishResult:
    # Lock order: publication, matches, sources, superseded adjustments (ADR-019).
    await repository.lock_publication(session)
    matches = await repository.lock_matches(session, [change.match_id for change in updates])
    if len(matches) != len(updates):
        raise UnknownReferenceError("The match does not exist.")
    await _check_sources(session, [*changes, *adjustments])
    revisions = await repository.get_revisions(
        session, [match.current_revision_id for match in matches.values()]
    )
    pending: list[_Pending] = []
    for change in changes:
        checksum = state_checksum(change.state)
        if isinstance(change, NewMatch):
            planned = await _plan_new(session, change, checksum)
        else:
            match = matches[change.match_id]
            planned = await _plan_update(
                session, change, match, revisions[match.current_revision_id], checksum,
                correction=cause == ReleaseCause.CORRECTION,
            )  # fmt: skip
        if planned is not None:
            pending.append(planned)
    pending_adjustments = await _plan_adjustments(session, adjustments)
    if not pending and not pending_adjustments:
        await session.rollback()
        return PublishResult(release=None)

    release = DatasetRelease(
        version=await repository.next_release_version(session),
        cause=cause,
        created_by=created_by,
        note=note,
    )
    session.add(release)
    await session.flush()
    # Enqueued before the rows it announces: any later failure rolls it back with them.
    await _enqueue_data_changed(session, release, pending, pending_adjustments)
    match_ids: list[uuid.UUID] = []
    for item in pending:
        match_ids.append(await _write(session, release.version, item))
    adjustment_ids: list[uuid.UUID] = []
    for adjustment in pending_adjustments:
        adjustment_ids.append(await _write_adjustment(session, release.version, adjustment))
    await session.commit()
    return PublishResult(
        release=release,
        match_ids=match_ids,
        revisions_written=len(pending),
        adjustment_ids=adjustment_ids,
    )


async def _enqueue_data_changed(
    session: AsyncSession,
    release: DatasetRelease,
    pending: Sequence[_Pending],
    adjustments: Sequence[_PendingAdjustment],
) -> None:
    """One bounded ``data.changed`` event: counts and stage ids, never a list of rows."""
    stage_ids = {
        item.change.stage_id if isinstance(item, _PendingNew) else item.match.stage_id
        for item in pending
    } | {item.stage_id for item in adjustments}
    await events.enqueue(
        session,
        event_type=events.DATA_CHANGED,
        aggregate_type="dataset_release",
        aggregate_id=str(release.version),
        dataset_version=release.version,
        payload={
            "schema_version": 1,
            "dataset_version": release.version,
            "cause": release.cause,
            "stage_ids": sorted(str(stage_id) for stage_id in stage_ids),
            "match_revisions": len(pending),
            "point_adjustments": len(adjustments),
        },
    )


def _check_adjustment(item: AdjustmentChange) -> None:
    """The rules that need no database (the CHECKs enforce them again)."""
    if not isinstance(item, AdjustmentRevocation) and (
        item.points == 0 or abs(item.points) > MAX_ADJUSTMENT_POINTS
    ):
        raise InvalidAdjustmentError("Adjustment points must be non-zero and within 99.")
    if not item.reason.strip():
        raise InvalidAdjustmentError("An adjustment needs a reason.")


def _same_root(row: PointAdjustment, new: NewAdjustment) -> bool:
    return (
        row.supersedes_id is None
        and row.action == AdjustmentAction.APPLY
        and (row.participation_id, row.points, row.reason, row.effective_on)
        == (new.participation_id, new.points, new.reason, new.effective_on)
        and (row.effective_round_id, row.decision_uri, row.source_record_id)
        == (new.effective_round_id, new.decision_uri, new.source_record_id)
    )


async def _plan_adjustments(
    session: AsyncSession, adjustments: Sequence[AdjustmentChange]
) -> list[_PendingAdjustment]:
    superseded = [item.supersedes_id for item in adjustments if not isinstance(item, NewAdjustment)]
    targets = await repository.lock_adjustments(session, superseded)
    if len(targets) != len(superseded):
        raise UnknownReferenceError("The adjustment does not exist.")
    if any(target.action != AdjustmentAction.APPLY for target in targets.values()):
        raise InvalidAdjustmentError("A revoked adjustment cannot be superseded.")
    if await repository.superseded_ids(session, superseded):
        raise MatchVersionConflictError("The adjustment was already superseded.")
    planned: list[_PendingAdjustment] = []
    for item in adjustments:
        if not isinstance(item, NewAdjustment):
            target = targets[item.supersedes_id]
            planned.append(_PendingAdjustment(target.stage_id, target.participation_id, item))
            continue
        await _stage(session, item.stage_id)
        if item.slot is not None:
            existing = await repository.get_adjustment_by_slot(session, item.stage_id, item.slot)
            if existing is not None:
                if _same_root(existing, item):
                    continue  # re-import of an identical decision
                raise SlotConflictError(
                    "The stage already has a different adjustment in this slot."
                )
        planned.append(_PendingAdjustment(item.stage_id, item.participation_id, item))
    return planned


async def _write_adjustment(
    session: AsyncSession, dataset_version: int, item: _PendingAdjustment
) -> uuid.UUID:
    change = item.change
    row = PointAdjustment(
        id=uuid.uuid4(),
        stage_id=item.stage_id,
        participation_id=item.participation_id,
        action=AdjustmentAction.APPLY,
        reason=change.reason,
        decision_uri=change.decision_uri,
        effective_on=change.effective_on,
        source_record_id=change.source_record_id,
        dataset_version=dataset_version,
    )
    if isinstance(change, AdjustmentRevocation):
        row.action = AdjustmentAction.REVOKE
    else:
        row.points = change.points
        row.effective_round_id = change.effective_round_id
    if isinstance(change, NewAdjustment):
        row.slot = change.slot
    else:
        row.supersedes_id = change.supersedes_id
    session.add(row)
    await session.flush()
    return row.id


async def _check_sources(
    session: AsyncSession, changes: Sequence[NewMatch | MatchUpdate | AdjustmentChange]
) -> None:
    """Locks the sources after the matches (lock order: publication, matches, sources)."""
    record_ids = {change.source_record_id for change in changes} - {None}
    records = await provenance.lock_publishable_records(
        session, sorted(record_id for record_id in record_ids if record_id is not None)
    )
    if len(records) != len(record_ids):
        raise UnknownReferenceError("The source record does not exist.")
    if not all(record.publishable for record in records.values()):
        raise provenance.SourceUsageNotPermittedError(
            "The source's licence does not allow publishing this data."
        )


async def _write(session: AsyncSession, dataset_version: int, item: _Pending) -> uuid.UUID:
    if isinstance(item, _PendingNew):
        new = item.change
        revision_id = uuid.uuid4()
        match = Match(
            id=uuid.uuid4(),
            season_id=item.season_id,
            stage_id=new.stage_id,
            round_id=new.round_id,
            home_participation_id=new.home_participation_id,
            away_participation_id=new.away_participation_id,
            leg=new.leg,
            slot=new.slot,
            current_revision_id=revision_id,
            current_version=1,
            status=new.state.status,
            time_precision=new.state.time_precision,
            local_date=new.state.local_date,
            scheduled_at=new.state.scheduled_at,
        )
        session.add(match)
        await session.flush()  # the match first; its pointer is checked at COMMIT
        revision = _revision(
            match.id, 1, dataset_version, new.state, new.observed_at, item.checksum,
            new.source_record_id, revision_id,
        )  # fmt: skip
        session.add(revision)
        await session.flush()
        return match.id
    match = item.match
    revision = _revision(
        match.id, match.current_version + 1, dataset_version, item.change.state,
        item.change.observed_at, item.checksum, item.change.source_record_id,
    )  # fmt: skip
    session.add(revision)
    await session.flush()
    _project(match, revision)
    await session.flush()
    return match.id
