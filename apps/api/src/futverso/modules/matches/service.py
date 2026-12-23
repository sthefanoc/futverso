"""Match write service: one transactional entry point, ``publish_release`` (ADR-008).

Not exposed over HTTP (the public API is read-only); ingestion (Stage 03) and the admin
CLI (02.5) call it. Every accepted change becomes a new immutable revision in one new
dataset release; nothing is updated in place except the match projection.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import AppError
from futverso.modules.catalog import public
from futverso.modules.catalog.public import StageContext
from futverso.modules.matches import repository
from futverso.modules.matches.errors import (
    CONSTRAINT_ERRORS,
    MatchValidationError,
    MatchVersionConflictError,
    SlotConflictError,
    UnknownReferenceError,
)
from futverso.modules.matches.models import (
    DatasetRelease,
    Match,
    MatchRevision,
    MatchStatus,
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
class PublishResult:
    """``release`` is None when every change was a no-op (nothing was written)."""

    release: DatasetRelease | None
    match_ids: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    revisions_written: int = 0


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
    changes: Sequence[NewMatch | MatchUpdate],
    note: str | None = None,
) -> PublishResult:
    """Publish ``changes`` as one dataset release, all or nothing.

    No-op changes (the same material state as the current revision, or an identical
    fixture in an existing slot) are dropped; when nothing is left no release is created.
    Only a ``correction`` may leave the status graph or change a published result.

    Licence gate (ADR-018): a change may name the ``source_record_id`` it was observed in,
    and every ``ingestion`` change must. The record's source must be approved for storage
    and display; it stays share-locked until the release commits, so a concurrent licence
    review waits (or, if it committed first, is seen).

    Raises:
        MatchValidationError (and subclasses): a rule or database CHECK is violated.
        MatchVersionConflictError: a match moved on since ``expected_version``.
        SlotConflictError: the slot holds a different match.
        UnknownReferenceError: a stage, match or source record does not exist.
        SourceUsageNotPermittedError: a record's source may not be published.
    """
    updates = [change for change in changes if isinstance(change, MatchUpdate)]
    if len({change.match_id for change in updates}) != len(updates):
        raise MatchValidationError("A match may change only once per release.")
    for change in changes:
        check_kickoff(change.state, change.observed_at)
        if cause == ReleaseCause.INGESTION and change.source_record_id is None:
            raise MatchValidationError("An ingested change needs its source record.")
    try:
        return await _publish(session, cause, created_by, note, changes, updates)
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
) -> PublishResult:
    await repository.lock_publication(session)
    matches = await repository.lock_matches(session, [change.match_id for change in updates])
    if len(matches) != len(updates):
        raise UnknownReferenceError("The match does not exist.")
    await _check_sources(session, changes)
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
    if not pending:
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
    match_ids: list[uuid.UUID] = []
    for item in pending:
        match_ids.append(await _write(session, release.version, item))
    await session.commit()
    return PublishResult(release=release, match_ids=match_ids, revisions_written=len(pending))


async def _check_sources(session: AsyncSession, changes: Sequence[NewMatch | MatchUpdate]) -> None:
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
