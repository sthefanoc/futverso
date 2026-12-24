"""Pure match rules: status machine, kickoff precision, legs, scores and checksum."""

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import product

import pytest

from futverso.modules.catalog.models import StageType
from futverso.modules.catalog.public import KnockoutRules, StageContext
from futverso.modules.matches.errors import (
    InvalidLegError,
    InvalidScoreError,
    InvalidStatusTransitionError,
    MatchValidationError,
)
from futverso.modules.matches.models import MatchStatus as S
from futverso.modules.matches.models import TimePrecision
from futverso.modules.matches.rules import (
    MatchState,
    Score,
    check_kickoff,
    check_leg,
    check_score,
    check_transition,
    state_checksum,
)

ALLOWED = {
    S.SCHEDULED: "scheduled live postponed cancelled finished abandoned awarded",
    S.LIVE: "live suspended finished abandoned",
    S.SUSPENDED: "suspended live finished abandoned awarded",
    S.POSTPONED: "postponed scheduled live finished cancelled abandoned awarded",
    S.ABANDONED: "abandoned scheduled live finished awarded cancelled",
    S.FINISHED: "finished",  # an award over a played match is a correction
    S.AWARDED: "awarded",  # and so is turning an award back into a played result
    S.CANCELLED: "cancelled",
}
UNKNOWN = TimePrecision.UNKNOWN
KICKOFF = datetime(2031, 8, 8, 23, 30, tzinfo=UTC)


def _state(status: S, regular: Score | None = None, **kwargs: object) -> MatchState:
    return MatchState(status=status, time_precision=UNKNOWN, regular=regular, **kwargs)  # pyright: ignore[reportArgumentType]


def _stage(
    stage_type: StageType = StageType.KNOCKOUT,
    legs: int | None = 1,
    *,
    extra_time: bool = True,
    penalties: bool = True,
) -> StageContext:
    knockout = (
        None
        if legs is None
        else KnockoutRules(
            legs=legs, away_goals=False, extra_time=extra_time, penalty_shootout=penalties
        )
    )
    return StageContext(id=uuid.uuid4(), season_id=uuid.uuid4(), type=stage_type, knockout=knockout)


@pytest.mark.parametrize(("before", "after"), list(product(S, S)))
def test_transition_matrix(before: S, after: S) -> None:
    previous = _state(before)
    new = _state(after)
    if after.value in ALLOWED[before].split():
        check_transition(previous, new, correction=False)
    else:
        with pytest.raises(InvalidStatusTransitionError):
            check_transition(previous, new, correction=False)
    check_transition(previous, new, correction=True)  # corrections may leave the graph


@pytest.mark.parametrize("status", list(S))
def test_a_first_revision_may_start_in_any_status(status: S) -> None:
    check_transition(None, _state(status), correction=False)


@pytest.mark.parametrize("status", [S.FINISHED, S.AWARDED])
def test_only_a_correction_changes_a_published_result(status: S) -> None:
    previous = _state(status, Score(2, 1))
    changed = _state(status, Score(2, 2))
    with pytest.raises(InvalidStatusTransitionError):
        check_transition(previous, changed, correction=False)
    check_transition(previous, changed, correction=True)
    check_transition(previous, _state(status, Score(2, 1), note="Revisado"), correction=False)


def test_exact_kickoff_local_date_within_one_day() -> None:
    state = MatchState(
        status=S.SCHEDULED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=KICKOFF,
        local_date=date(2031, 8, 8),
    )
    check_kickoff(state, KICKOFF)
    check_kickoff(
        MatchState(
            status=S.SCHEDULED,
            time_precision=TimePrecision.EXACT,
            scheduled_at=KICKOFF,
            local_date=date(2031, 8, 9),
        ),
        KICKOFF,
    )
    with pytest.raises(MatchValidationError):
        check_kickoff(
            MatchState(
                status=S.SCHEDULED,
                time_precision=TimePrecision.EXACT,
                scheduled_at=KICKOFF,
                local_date=date(2031, 8, 10),
            ),
            KICKOFF,
        )


def test_exact_kickoff_needs_time_and_date() -> None:
    with pytest.raises(MatchValidationError):
        check_kickoff(MatchState(status=S.SCHEDULED, time_precision=TimePrecision.EXACT), KICKOFF)


def test_kickoff_offsets_are_accepted() -> None:
    local = KICKOFF.astimezone(timezone(timedelta(hours=-3)))
    state = MatchState(
        status=S.SCHEDULED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=local,
        local_date=date(2031, 8, 8),
    )
    check_kickoff(state, KICKOFF)


@pytest.mark.parametrize("field", ["scheduled_at", "observed_at"])
def test_naive_datetimes_are_rejected(field: str) -> None:
    naive = datetime(2031, 8, 8, 20, 30)
    state = MatchState(
        status=S.SCHEDULED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=naive if field == "scheduled_at" else KICKOFF,
        local_date=date(2031, 8, 8),
    )
    with pytest.raises(MatchValidationError):
        check_kickoff(state, naive if field == "observed_at" else KICKOFF)


def test_date_only_and_unknown_kickoffs() -> None:
    date_only = MatchState(
        status=S.POSTPONED, time_precision=TimePrecision.DATE_ONLY, local_date=date(2031, 8, 8)
    )
    check_kickoff(date_only, KICKOFF)
    check_kickoff(MatchState(status=S.POSTPONED, time_precision=UNKNOWN), KICKOFF)


def test_legs() -> None:
    check_leg(_stage(StageType.LEAGUE, None), None)
    check_leg(_stage(legs=2), 1)
    check_leg(_stage(legs=2), 2)
    check_leg(_stage(StageType.PLAYOFF, legs=1), 1)
    for stage, leg in [
        (_stage(StageType.LEAGUE, None), 1),
        (_stage(StageType.GROUP, 2), 1),
        (_stage(StageType.KNOCKOUT, None), 1),
        (_stage(legs=2), 3),
        (_stage(legs=1), 0),
    ]:
        with pytest.raises(InvalidLegError):
            check_leg(stage, leg)


def _finished(
    regular: Score, extra: Score | None = None, penalties: Score | None = None
) -> MatchState:
    return MatchState(
        status=S.FINISHED,
        time_precision=UNKNOWN,
        regular=regular,
        extra_time=extra,
        penalties=penalties,
    )


def test_valid_knockout_scores() -> None:
    check_score(_finished(Score(1, 1), Score(1, 1), Score(5, 4)), _stage(), None)
    check_score(_finished(Score(2, 2), Score(1, 0)), _stage(), None)
    check_score(_finished(Score(0, 1), Score(0, 0), Score(4, 3)), _stage(legs=2), 2)
    check_score(_finished(Score(3, 0)), _stage(StageType.LEAGUE, None), None)


@pytest.mark.parametrize(
    ("state", "stage", "leg"),
    [
        (_finished(Score(1, 1), penalties=Score(4, 3)), _stage(StageType.LEAGUE, None), None),
        (_finished(Score(1, 1), Score(0, 0)), _stage(StageType.GROUP, 1), None),
        (_finished(Score(1, 1), Score(0, 0)), _stage(legs=2), 1),
        (_finished(Score(1, 1), Score(0, 0)), _stage(legs=2), None),
        (_finished(Score(1, 1), Score(0, 0)), _stage(extra_time=False), None),
        (_finished(Score(1, 1), penalties=Score(4, 3)), _stage(penalties=False), None),
        (_finished(Score(2, 1), Score(0, 0)), _stage(), None),
        (_finished(Score(1, 1), Score(1, 0), Score(4, 3)), _stage(), None),
        (_finished(Score(2, 1), penalties=Score(4, 3)), _stage(), None),
    ],
)
def test_invalid_knockout_scores(state: MatchState, stage: StageContext, leg: int | None) -> None:
    with pytest.raises(InvalidScoreError):
        check_score(state, stage, leg)


def test_checksum_is_stable_and_offset_independent() -> None:
    state = MatchState(
        status=S.FINISHED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=KICKOFF,
        local_date=date(2031, 8, 8),
        regular=Score(2, 1),
        counted=True,
    )
    same_instant = MatchState(
        status=S.FINISHED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=KICKOFF.astimezone(timezone(timedelta(hours=-3))),
        local_date=date(2031, 8, 8),
        regular=Score(2, 1),
        counted=True,
    )
    assert state_checksum(state) == state_checksum(same_instant)
    # Cross-checked with: jq -cS . <canonical payload> | tr -d '\n' | sha256sum
    assert state_checksum(state) == (
        "41ff644baa0222598a2ebb1d0afb63473d636b541e3f5d989573bc354f49f8f9"
    )
    assert state_checksum(state) != state_checksum(_finished(Score(2, 1)))
