"""Coverage rules (task 03.5a, ADR-026): generated round robins and their mutations."""

import dataclasses
import uuid
from collections.abc import Sequence

import pytest

from futverso.modules.catalog.public import MemberFact, StageFacts, StageType
from futverso.modules.coverage.rules import (
    CertificationState,
    CoverageStatus,
    FeatureStatus,
    Reason,
    ReasonCode,
    SeasonInputs,
    Severity,
    assess,
    certification_state,
    check_stage,
    feature,
    grade,
    severity,
)
from futverso.modules.matches.public import MatchFact, MatchStatus

C = ReasonCode
STAGE = uuid.UUID(int=1)
RULESET = uuid.UUID(int=2)


def _club(index: int) -> uuid.UUID:
    return uuid.UUID(int=100 + index)


def _stage(n: int, expected: int | None, rounds: int, **changes: object) -> StageFacts:
    members = tuple(MemberFact(_club(i), None, True) for i in range(n))
    stage = StageFacts(
        id=STAGE, slug="liga", type=StageType.LEAGUE, sequence=1, ruleset_id=RULESET,
        expected=expected, legs=None, cards_required=False, members=members, rounds=rounds,
    )  # fmt: skip
    return dataclasses.replace(stage, **changes)  # pyright: ignore[reportArgumentType]


def _match(home: int, away: int, round_: int | None, **changes: object) -> MatchFact:
    match = MatchFact(
        id=uuid.uuid4(), stage_id=STAGE,
        round_id=None if round_ is None else uuid.UUID(int=10_000 + round_),
        home_participation_id=_club(home), away_participation_id=_club(away), leg=None,
        status=MatchStatus.FINISHED, counted=True, sourced=True,
    )  # fmt: skip
    return dataclasses.replace(match, **changes)  # pyright: ignore[reportArgumentType]


def round_robin(n: int, k: int) -> tuple[StageFacts, list[MatchFact]]:
    """``k`` cycles of the circle method; odd cycles swap home and away."""
    clubs: list[int | None] = [*range(n), *([None] if n % 2 else [])]
    size = len(clubs)
    matches: list[MatchFact] = []
    round_ = 0
    for cycle in range(k):
        order = clubs[:]
        for _ in range(size - 1):
            round_ += 1
            for i in range(size // 2):
                a, b = order[i], order[size - 1 - i]
                if a is None or b is None:
                    continue
                home, away = (a, b) if (cycle + round_ + i) % 2 == 0 else (b, a)
                if cycle % 2:
                    home, away = away, home
                matches.append(_match(home, away, round_))
            order = [order[0], order[-1], *order[1:-1]]
    pairs = n * (n - 1) // 2
    return _stage(n, k * pairs, round_), matches


def codes(reasons: Sequence[Reason]) -> dict[ReasonCode, int | None]:
    return {reason.code: reason.count for reason in reasons}


@pytest.mark.parametrize("n", [4, 5, 20, 24])
@pytest.mark.parametrize("k", [1, 2, 3])
def test_a_generated_round_robin_is_complete(n: int, k: int) -> None:
    stage, matches = round_robin(n, k)
    result = check_stage(stage, matches)
    assert result.reasons == ()
    assert result.expected_rounds == stage.rounds == k * (n - 1 if n % 2 == 0 else n)
    assert result.fixtures.status == result.scores.status == FeatureStatus.COMPLETE
    assert result.fixtures.observed == k * n * (n - 1) // 2


@pytest.fixture
def double() -> tuple[StageFacts, list[MatchFact]]:
    return round_robin(6, 2)


def test_a_missing_match_is_incomplete(double: tuple[StageFacts, list[MatchFact]]) -> None:
    stage, matches = double
    assert codes(check_stage(stage, matches[1:]).reasons) == {
        C.FIXTURES_INCOMPLETE: 1,
        C.SCORES_INCOMPLETE: 1,
    }


def test_an_extra_match_overplays_a_pair(double: tuple[StageFacts, list[MatchFact]]) -> None:
    stage, matches = double
    first = matches[0]
    extra = dataclasses.replace(first, id=uuid.uuid4())
    assert codes(check_stage(stage, [*matches, extra]).reasons) == {
        C.FIXTURES_EXCEED_EXPECTED: 1,
        C.PAIR_OVERPLAYED: 1,
        C.HOME_AWAY_IMBALANCE: 1,
        C.CLUB_TWICE_IN_ROUND: 2,
    }


def test_a_swapped_match_unbalances_home_and_away(
    double: tuple[StageFacts, list[MatchFact]],
) -> None:
    stage, matches = double
    first = matches[0]
    swapped = dataclasses.replace(
        first,
        home_participation_id=first.away_participation_id,
        away_participation_id=first.home_participation_id,
    )
    assert codes(check_stage(stage, [swapped, *matches[1:]]).reasons) == {C.HOME_AWAY_IMBALANCE: 1}


def test_odd_multiplicity_has_no_home_and_away_check() -> None:
    stage, matches = round_robin(4, 3)
    first = matches[0]
    swapped = dataclasses.replace(
        first,
        home_participation_id=first.away_participation_id,
        away_participation_id=first.home_participation_id,
    )
    assert check_stage(stage, [swapped, *matches[1:]]).reasons == ()


def test_round_problems(double: tuple[StageFacts, list[MatchFact]]) -> None:
    stage, matches = double
    unrounded = [dataclasses.replace(matches[0], round_id=None), *matches[1:]]
    assert codes(check_stage(stage, unrounded).reasons) == {C.MATCH_WITHOUT_ROUND: 1}
    fewer = dataclasses.replace(stage, rounds=stage.rounds - 1)
    assert codes(check_stage(fewer, matches).reasons) == {C.ROUND_COUNT_MISMATCH: 1}


def test_scores_count_only_counted_results(double: tuple[StageFacts, list[MatchFact]]) -> None:
    stage, matches = double
    changed = [
        dataclasses.replace(matches[0], status=MatchStatus.AWARDED),
        dataclasses.replace(matches[1], counted=False),
        dataclasses.replace(matches[2], status=MatchStatus.CANCELLED, counted=False),
        *matches[3:],
    ]
    result = check_stage(stage, changed)
    assert codes(result.reasons) == {C.SCORES_INCOMPLETE: 2}
    assert (result.fixtures.status, result.scores.status) == (
        FeatureStatus.COMPLETE,
        FeatureStatus.INCOMPLETE,
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"expected": None}, {C.EXPECTED_UNKNOWN: None}),
        ({"expected": 31}, {C.EXPECTED_NOT_ROUND_ROBIN: None}),
        ({"expected": 0}, {C.EXPECTED_NOT_ROUND_ROBIN: None}),
        # Every match then involves a club outside the stage's members.
        ({"members": ()}, {C.STAGE_WITHOUT_MEMBERS: None, C.MATCH_WITH_NON_MEMBER: 30}),
        (
            {"members": (MemberFact(_club(0), None, True),)},
            {C.STAGE_WITHOUT_MEMBERS: None, C.MATCH_WITH_NON_MEMBER: 30},
        ),
    ],
)
def test_an_unknown_schedule_checks_counts_only(
    changes: dict[str, object], expected: dict[C, int | None]
) -> None:
    stage, matches = round_robin(6, 2)
    result = check_stage(dataclasses.replace(stage, **changes), matches)  # pyright: ignore[reportArgumentType]
    assert codes(result.reasons) == expected
    assert result.expected_rounds is None
    assert result.fixtures.status == FeatureStatus.UNKNOWN


def test_an_ambiguous_expected_count(double: tuple[StageFacts, list[MatchFact]]) -> None:
    stage, matches = double
    assert codes(check_stage(stage, matches, ambiguous=True).reasons) == {
        C.EXPECTED_AMBIGUOUS: None
    }


def test_an_inactive_participant(double: tuple[StageFacts, list[MatchFact]]) -> None:
    stage, matches = double
    members = (dataclasses.replace(stage.members[0], active=False), *stage.members[1:])
    reasons = check_stage(dataclasses.replace(stage, members=members), matches).reasons
    assert codes(reasons) == {C.INACTIVE_PARTICIPANT: 1}


def test_a_group_stage() -> None:
    members = tuple(MemberFact(_club(i), "A" if i < 4 else "B", True) for i in range(8))
    stage = _stage(8, 12, 0, type=StageType.GROUP, members=members)
    matches = [
        _match(a, b, None if a < 4 else 1) for g in (0, 4) for a in range(g, g + 4)
        for b in range(a + 1, g + 4)
    ]  # fmt: skip
    assert codes(check_stage(stage, matches).reasons) == {
        C.MATCH_WITHOUT_ROUND: 6,
        C.CLUB_TWICE_IN_ROUND: 4,
    }
    cross = [_match(0, 4, None), _match(1, 99, None), *matches[2:]]
    reasons = codes(check_stage(stage, cross).reasons)
    assert (reasons[C.CROSS_GROUP_MATCH], reasons[C.MATCH_WITH_NON_MEMBER]) == (1, 1)


def _tie(leg: int, home: int, away: int) -> MatchFact:
    return _match(home, away, leg, leg=leg)


def test_a_two_legged_playoff() -> None:
    stage = _stage(2, 2, 2, type=StageType.PLAYOFF, legs=2, slug="playoff")
    played = [_tie(1, 1, 0), _tie(2, 0, 1)]
    result = check_stage(stage, played)
    assert (result.reasons, result.expected_rounds) == ((), None)
    assert codes(check_stage(stage, [*played, _tie(2, 1, 0)]).reasons) == {
        C.PAIR_OVERPLAYED: 1,
        C.DUPLICATE_LEG: 1,
        C.FIXTURES_EXCEED_EXPECTED: 1,
    }
    assert codes(check_stage(dataclasses.replace(stage, expected=3), played).reasons) == {
        C.EXPECTED_MISMATCH: None
    }
    single = dataclasses.replace(stage, type=StageType.KNOCKOUT, legs=None, expected=1)
    assert codes(check_stage(single, played[:1]).reasons) == {}


def test_features_and_severities() -> None:
    assert feature(None, 3).status == FeatureStatus.UNKNOWN
    assert feature(2, 3).status == FeatureStatus.EXCEEDED
    assert severity(C.STRUCTURE_ISSUE) == Severity.BLOCKING
    assert severity(C.QUARANTINED_RECORDS) == Severity.BLOCKING
    assert severity(C.SEASON_NOT_COMPLETED) == Severity.INCOMPLETE
    assert severity(C.UNPUBLISHED_RECORDS) == Severity.INCOMPLETE
    assert severity(C.NOT_CERTIFIED) == Severity.INFO
    assert Reason(C.PAIR_OVERPLAYED, "liga", 2).as_dict() == {
        "code": "PAIR_OVERPLAYED",
        "severity": "blocking",
        "stage": "liga",
        "count": 2,
    }


def test_grade_orders_reasons_and_decides_readiness() -> None:
    assert grade([]) == (CoverageStatus.PARTIAL, (Reason(C.NOT_CERTIFIED),), True)
    status, reasons, ready = grade(
        [Reason(C.SCORES_INCOMPLETE, "b", 1), Reason(C.FIXTURES_INCOMPLETE, "b", 1),
         Reason(C.SCORES_INCOMPLETE, "a", 1), Reason(C.PAIR_OVERPLAYED, "a", 1)]
    )  # fmt: skip
    assert (status, ready) == (CoverageStatus.BLOCKED, False)
    assert [(r.code, r.stage) for r in reasons] == [
        (C.PAIR_OVERPLAYED, "a"),
        (C.FIXTURES_INCOMPLETE, "b"),
        (C.SCORES_INCOMPLETE, "a"),
        (C.SCORES_INCOMPLETE, "b"),
        (C.NOT_CERTIFIED, None),
    ]


def test_assess_a_complete_season() -> None:
    league, matches = round_robin(4, 2)
    playoff = _stage(2, 2, 2, id=uuid.UUID(int=3), slug="playoff", type=StageType.PLAYOFF,
                     legs=2, ruleset_id=uuid.UUID(int=4))  # fmt: skip
    legs = [dataclasses.replace(_tie(1, 1, 0), stage_id=playoff.id),
            dataclasses.replace(_tie(2, 0, 1), stage_id=playoff.id)]  # fmt: skip
    result = assess(
        SeasonInputs(completed=True, stages=[league, playoff], matches=[*matches, *legs])
    )
    assert (result.status, result.ready_for_certification) == (CoverageStatus.PARTIAL, True)
    assert result.reasons == (Reason(C.NOT_CERTIFIED),)
    assert (result.fixtures.expected, result.fixtures.observed) == (14, 14)
    assert result.scores.status == FeatureStatus.COMPLETE
    assert result.cards_required is False


def test_assess_season_reasons() -> None:
    league, matches = round_robin(4, 2)
    unsourced = [dataclasses.replace(matches[0], sourced=False), *matches[1:]]
    inputs = SeasonInputs(
        completed=False, stages=[dataclasses.replace(league, cards_required=True)],
        matches=unsourced, structure_issues=2, unapproved_sources=1, open_errors=3,
        quarantined=4, unpublished=5,
    )  # fmt: skip
    result = assess(inputs)
    assert result.status == CoverageStatus.BLOCKED
    assert [(r.code, r.count) for r in result.reasons] == [
        (C.STRUCTURE_ISSUE, 2),
        (C.SOURCE_NOT_APPROVED, 1),
        (C.OPEN_INGESTION_ERRORS, 3),
        (C.QUARANTINED_RECORDS, 4),
        (C.SEASON_NOT_COMPLETED, None),
        (C.MATCH_WITHOUT_SOURCE, 1),
        (C.REQUIRED_DATA_NOT_COLLECTED, None),
        (C.UNPUBLISHED_RECORDS, 5),
        (C.NOT_CERTIFIED, None),
    ]
    assert result.cards_required is True


def test_assess_shared_expected_counts_and_unknown_totals() -> None:
    league, matches = round_robin(4, 1)
    other = dataclasses.replace(league, id=uuid.UUID(int=9), slug="liga-b")
    result = assess(SeasonInputs(completed=True, stages=[league, other], matches=matches))
    assert codes(result.reasons) == {C.EXPECTED_AMBIGUOUS: None, C.NOT_CERTIFIED: None}
    assert result.fixtures.status == FeatureStatus.UNKNOWN
    empty = assess(SeasonInputs(completed=True, stages=[], matches=[]))
    assert (empty.fixtures.status, empty.ready_for_certification) == (FeatureStatus.UNKNOWN, False)
    assert codes(empty.reasons) == {C.SEASON_WITHOUT_STAGES: None, C.NOT_CERTIFIED: None}


def test_a_stage_result_as_a_dict() -> None:
    stage, matches = round_robin(4, 1)
    assert check_stage(stage, matches[1:]).as_dict() == {
        "slug": "liga",
        "type": "league",
        "expected_rounds": 3,
        "rounds": 3,
        "fixtures": {"expected_count": 6, "observed_count": 5, "status": "incomplete"},
        "scores": {"expected_count": 6, "observed_count": 5, "status": "incomplete"},
    }


@pytest.mark.parametrize(
    ("action", "version", "ready", "state"),
    [
        (None, None, True, CertificationState.NONE),
        ("revoke", 6, True, CertificationState.REVOKED),
        ("certify", 6, True, CertificationState.CERTIFIED),
        ("certify", 5, True, CertificationState.LAPSED),  # a later release
        ("certify", 6, False, CertificationState.LAPSED),  # a new reason
    ],
)
def test_certification_state(
    action: str | None, version: int | None, ready: bool, state: CertificationState
) -> None:
    assert certification_state(action, version, 6, ready=ready) == state


def test_withheld_results_block_and_lapse_a_certification() -> None:
    stage, matches = round_robin(4, 2)
    result = assess(SeasonInputs(completed=True, stages=[stage], matches=matches, withheld=2))
    assert codes(result.reasons)[C.RESULTS_WITHHELD] == 2
    assert severity(C.RESULTS_WITHHELD) == Severity.BLOCKING
    assert (result.status, result.ready_for_certification) == (CoverageStatus.BLOCKED, False)
    lapsed = certification_state("certify", 7, 7, ready=result.ready_for_certification)
    assert lapsed == CertificationState.LAPSED
