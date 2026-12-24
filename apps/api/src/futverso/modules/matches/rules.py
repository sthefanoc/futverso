"""Pure match rules: the status machine, score rules, kickoff precision and checksum.

No database access. PostgreSQL enforces the per-row invariants with CHECKs; these
functions add the rules that need the previous state or the stage's ruleset.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from futverso.modules.catalog.models import StageType
from futverso.modules.catalog.public import StageContext
from futverso.modules.matches.errors import (
    InvalidLegError,
    InvalidScoreError,
    InvalidStatusTransitionError,
    MatchValidationError,
)
from futverso.modules.matches.models import MatchStatus, TimePrecision

S = MatchStatus

# Allowed next statuses (each includes itself: a same-status revision changes another
# material field). ``live`` may be skipped: sources report observations, not every state.
TRANSITIONS: dict[MatchStatus, frozenset[MatchStatus]] = {
    S.SCHEDULED: frozenset(
        {S.SCHEDULED, S.LIVE, S.POSTPONED, S.CANCELLED, S.FINISHED, S.ABANDONED, S.AWARDED}
    ),
    S.LIVE: frozenset({S.LIVE, S.SUSPENDED, S.FINISHED, S.ABANDONED}),
    S.SUSPENDED: frozenset({S.SUSPENDED, S.LIVE, S.FINISHED, S.ABANDONED, S.AWARDED}),
    S.POSTPONED: frozenset(
        {S.POSTPONED, S.SCHEDULED, S.LIVE, S.FINISHED, S.CANCELLED, S.ABANDONED, S.AWARDED}
    ),
    S.ABANDONED: frozenset({S.ABANDONED, S.SCHEDULED, S.LIVE, S.FINISHED, S.AWARDED, S.CANCELLED}),
    # Moving between a played result and an award, in either direction, is a correction
    # (owner decisions, 2026-12-23).
    S.FINISHED: frozenset({S.FINISHED}),
    S.AWARDED: frozenset({S.AWARDED}),
    S.CANCELLED: frozenset({S.CANCELLED}),
}
_RESULTS = frozenset({S.FINISHED, S.AWARDED})
_KNOCKOUT_STAGES = frozenset({StageType.KNOCKOUT, StageType.PLAYOFF})
_MAX_LOCAL_DATE_OFFSET = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Score:
    home: int
    away: int


@dataclass(frozen=True, slots=True)
class MatchState:
    """The material fields of one revision (``observed_at`` is not material).

    ``regular`` is regular time with stoppage; ``extra_time`` only the goals scored in
    extra time; ``penalties`` the shoot-out, never goals.
    """

    status: MatchStatus
    time_precision: TimePrecision
    scheduled_at: datetime | None = None
    local_date: date | None = None
    venue_id: uuid.UUID | None = None
    neutral_venue: bool = False
    regular: Score | None = None
    extra_time: Score | None = None
    penalties: Score | None = None
    counted: bool = False
    note: str | None = None

    def scores(self) -> tuple[Score | None, Score | None, Score | None]:
        return self.regular, self.extra_time, self.penalties


def check_transition(previous: MatchState | None, new: MatchState, *, correction: bool) -> None:
    """A first revision may start in any status; later ones follow ``TRANSITIONS``.

    A correction may leave the graph. Only a correction may change the score of a
    finished or awarded match.
    """
    if previous is None or correction:
        return
    if new.status not in TRANSITIONS[previous.status]:
        raise InvalidStatusTransitionError("This status change is not allowed.")
    if previous.status in _RESULTS and new.scores() != previous.scores():
        raise InvalidStatusTransitionError("Only a correction may change a published result.")


def check_kickoff(state: MatchState, observed_at: datetime) -> None:
    """Aware datetimes only; an exact kickoff's local date is within a day of its UTC date.

    The precision/columns consistency itself is a database CHECK.
    """
    for value in (state.scheduled_at, observed_at):
        if value is not None and value.utcoffset() is None:
            raise MatchValidationError("Datetimes must include a time zone.")
    if state.time_precision == TimePrecision.EXACT:
        if state.scheduled_at is None or state.local_date is None:
            raise MatchValidationError("An exact kickoff needs a time and a local date.")
        utc_date = state.scheduled_at.astimezone(UTC).date()
        if abs(state.local_date - utc_date) > _MAX_LOCAL_DATE_OFFSET:
            raise MatchValidationError("The local date does not match the kickoff time.")


def check_leg(stage: StageContext, leg: int | None) -> None:
    """``leg`` only on knockout or playoff stages with knockout rules, within their legs."""
    if leg is None:
        return
    if stage.type not in _KNOCKOUT_STAGES or stage.knockout is None:
        raise InvalidLegError("Only knockout stages have legs.")
    if not 1 <= leg <= stage.knockout.legs:
        raise InvalidLegError("The leg is outside the stage's legs.")


def check_score(state: MatchState, stage: StageContext, leg: int | None) -> None:
    """Extra time and penalties follow the effective knockout rules.

    They are allowed on a single-leg tie or on the last leg. On a single-leg tie extra
    time needs a level regular score and penalties a level score after extra time. The
    two-legged aggregate is checked by standings (Stage 04).
    """
    if state.extra_time is None and state.penalties is None:
        return
    knockout = stage.knockout
    if stage.type not in _KNOCKOUT_STAGES or knockout is None:
        raise InvalidScoreError("Extra time and penalties exist only in knockout stages.")
    if knockout.legs > 1 and leg != knockout.legs:
        raise InvalidScoreError("Extra time and penalties are played only in the last leg.")
    if state.extra_time is not None and not knockout.extra_time:
        raise InvalidScoreError("The stage's rules have no extra time.")
    if state.penalties is not None and not knockout.penalty_shootout:
        raise InvalidScoreError("The stage's rules have no penalty shoot-out.")
    regular = state.regular
    if regular is None or knockout.legs > 1:
        return
    if state.extra_time is not None and regular.home != regular.away:
        raise InvalidScoreError("Extra time follows a level score only.")
    extra = state.extra_time or Score(0, 0)
    if state.penalties is not None and regular.home + extra.home != regular.away + extra.away:
        raise InvalidScoreError("A shoot-out follows a level score only.")


def _score(score: Score | None) -> list[int] | None:
    return None if score is None else [score.home, score.away]


def state_checksum(state: MatchState) -> str:
    """SHA-256 of the canonical JSON of the material fields (ADR-008).

    ``scheduled_at`` is serialized in UTC with microseconds, so equal instants hash
    equally whatever their offset.
    """
    payload = {
        "status": state.status.value,
        "time_precision": state.time_precision.value,
        "scheduled_at": None
        if state.scheduled_at is None
        else state.scheduled_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "local_date": None if state.local_date is None else state.local_date.isoformat(),
        "venue_id": None if state.venue_id is None else str(state.venue_id),
        "neutral_venue": state.neutral_venue,
        "regular": _score(state.regular),
        "extra_time": _score(state.extra_time),
        "penalties": _score(state.penalties),
        "counted": state.counted,
        "note": state.note,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
