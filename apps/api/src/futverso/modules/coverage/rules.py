"""Coverage rules (task 03.5a, ADR-026): what a season's data covers and what it lacks.

Pure: the service loads the facts, these functions decide. The expected schedule comes
from the effective ruleset's ``scheduled_games_expected`` (E) and the stage's members:

- league or group stage: a round robin played ``k`` times, ``k = E / pairs`` where
  ``pairs`` is ``C(n, 2)`` (summed over the groups). E not a positive multiple of
  ``pairs`` is ``EXPECTED_NOT_ROUND_ROBIN``. A league has ``k (n - 1)`` rounds for an
  even ``n`` and ``k n`` for an odd one;
- knockout or playoff stage: E matches in ties of ``legs`` matches each;
- a ruleset with E shared by several stages of the season: E cannot be split between
  them, ``EXPECTED_AMBIGUOUS``.

Every reason has a severity: a blocking reason means the data contradicts its rules or
cannot be published; an incomplete one means something is still missing. A season is
``blocked`` with any blocking reason, otherwise ``partial``. ``complete`` is reserved for
a certified season (task 03.5b), so ``NOT_CERTIFIED`` is always a reason, and a season
is ready for certification when it is the only one.

Certification (task 03.5b): a season is ``certified`` while its latest certification row
is a ``certify`` of the current data version and the season is still ready; a later data
version or a new reason makes it ``lapsed``, a ``revoke`` row makes it ``revoked``.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import comb
from typing import Any

from futverso.modules.catalog.public import StageFacts, StageType
from futverso.modules.matches.public import MatchFact, MatchStatus


class Severity(StrEnum):
    BLOCKING = "blocking"
    INCOMPLETE = "incomplete"
    INFO = "info"


class CoverageStatus(StrEnum):
    COMPLETE = "complete"  # certified (task 03.5b); never computed here
    PARTIAL = "partial"
    BLOCKED = "blocked"


class CertificationState(StrEnum):
    NONE = "none"  # never certified
    CERTIFIED = "certified"
    LAPSED = "lapsed"  # certified, then the data or the readiness changed
    REVOKED = "revoked"


def certification_state(
    latest_action: str | None, certified_version: int | None, data_version: int, *, ready: bool
) -> CertificationState:
    """The state of a season whose latest certification row has ``latest_action``."""
    if latest_action is None:
        return CertificationState.NONE
    if latest_action == "revoke":
        return CertificationState.REVOKED
    if certified_version == data_version and ready:
        return CertificationState.CERTIFIED
    return CertificationState.LAPSED


class FeatureStatus(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    EXCEEDED = "exceeded"
    UNKNOWN = "unknown"
    NOT_COLLECTED = "not_collected"


class ReasonCode(StrEnum):
    # Blocking: the data contradicts its rules or cannot be published.
    STRUCTURE_ISSUE = "STRUCTURE_ISSUE"
    EXPECTED_NOT_ROUND_ROBIN = "EXPECTED_NOT_ROUND_ROBIN"
    EXPECTED_MISMATCH = "EXPECTED_MISMATCH"
    FIXTURES_EXCEED_EXPECTED = "FIXTURES_EXCEED_EXPECTED"
    PAIR_OVERPLAYED = "PAIR_OVERPLAYED"
    HOME_AWAY_IMBALANCE = "HOME_AWAY_IMBALANCE"
    DUPLICATE_LEG = "DUPLICATE_LEG"
    CROSS_GROUP_MATCH = "CROSS_GROUP_MATCH"
    MATCH_WITH_NON_MEMBER = "MATCH_WITH_NON_MEMBER"
    CLUB_TWICE_IN_ROUND = "CLUB_TWICE_IN_ROUND"
    ROUND_COUNT_MISMATCH = "ROUND_COUNT_MISMATCH"
    SOURCE_NOT_APPROVED = "SOURCE_NOT_APPROVED"
    OPEN_INGESTION_ERRORS = "OPEN_INGESTION_ERRORS"
    QUARANTINED_RECORDS = "QUARANTINED_RECORDS"
    RESULTS_WITHHELD = "RESULTS_WITHHELD"  # a source takedown hides results (ADR-030)
    # Incomplete: something is still missing.
    SEASON_NOT_COMPLETED = "SEASON_NOT_COMPLETED"
    SEASON_WITHOUT_STAGES = "SEASON_WITHOUT_STAGES"
    STAGE_WITHOUT_MEMBERS = "STAGE_WITHOUT_MEMBERS"
    EXPECTED_UNKNOWN = "EXPECTED_UNKNOWN"
    EXPECTED_AMBIGUOUS = "EXPECTED_AMBIGUOUS"
    INACTIVE_PARTICIPANT = "INACTIVE_PARTICIPANT"
    MATCH_WITHOUT_ROUND = "MATCH_WITHOUT_ROUND"
    FIXTURES_INCOMPLETE = "FIXTURES_INCOMPLETE"
    SCORES_INCOMPLETE = "SCORES_INCOMPLETE"
    MATCH_WITHOUT_SOURCE = "MATCH_WITHOUT_SOURCE"
    REQUIRED_DATA_NOT_COLLECTED = "REQUIRED_DATA_NOT_COLLECTED"
    UNPUBLISHED_RECORDS = "UNPUBLISHED_RECORDS"
    # Info.
    NOT_CERTIFIED = "NOT_CERTIFIED"


_ORDER = {code: index for index, code in enumerate(ReasonCode)}
_FIRST_INCOMPLETE = _ORDER[ReasonCode.SEASON_NOT_COMPLETED]
_SEVERITY_ORDER = {Severity.BLOCKING: 0, Severity.INCOMPLETE: 1, Severity.INFO: 2}
_KNOCKOUT = frozenset({StageType.KNOCKOUT, StageType.PLAYOFF})
_RESULTS = frozenset({MatchStatus.FINISHED, MatchStatus.AWARDED})


def severity(code: ReasonCode) -> Severity:
    if code == ReasonCode.NOT_CERTIFIED:
        return Severity.INFO
    return Severity.BLOCKING if _ORDER[code] < _FIRST_INCOMPLETE else Severity.INCOMPLETE


@dataclass(frozen=True, slots=True)
class Reason:
    code: ReasonCode
    stage: str | None = None  # the stage's slug; ``None`` for a season-wide reason
    count: int | None = None  # how many offending items, where that is countable

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "severity": severity(self.code).value,
            "stage": self.stage,
            "count": self.count,
        }


def _sort_key(reason: Reason) -> tuple[int, int, str]:
    return (_SEVERITY_ORDER[severity(reason.code)], _ORDER[reason.code], reason.stage or "")


@dataclass(frozen=True, slots=True)
class Feature:
    expected: int | None
    observed: int
    status: FeatureStatus

    def as_dict(self) -> dict[str, Any]:
        return {
            "expected_count": self.expected,
            "observed_count": self.observed,
            "status": self.status.value,
        }


def feature(expected: int | None, observed: int) -> Feature:
    if expected is None:
        status = FeatureStatus.UNKNOWN
    elif observed > expected:
        status = FeatureStatus.EXCEEDED
    elif observed < expected:
        status = FeatureStatus.INCOMPLETE
    else:
        status = FeatureStatus.COMPLETE
    return Feature(expected, observed, status)


@dataclass(frozen=True, slots=True)
class StageResult:
    slug: str
    type: StageType
    expected_rounds: int | None
    rounds: int
    fixtures: Feature
    scores: Feature
    reasons: tuple[Reason, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "type": self.type.value,
            "expected_rounds": self.expected_rounds,
            "rounds": self.rounds,
            "fixtures": self.fixtures.as_dict(),
            "scores": self.scores.as_dict(),
        }


def _over(counts: Counter[Any], limit: int) -> int:
    return sum(count > limit for count in counts.values())


def check_stage(
    stage: StageFacts, matches: Sequence[MatchFact], *, ambiguous: bool = False
) -> StageResult:
    """Check one stage's matches against the schedule its ruleset implies."""
    reasons: list[Reason] = []

    def add(code: ReasonCode, count: int | None = None) -> None:
        if count != 0:
            reasons.append(Reason(code, stage.slug, count))

    groups = Counter(member.group_code for member in stage.members)
    add(ReasonCode.INACTIVE_PARTICIPANT, sum(not member.active for member in stage.members))
    knockout = stage.type in _KNOCKOUT
    expected: int | None = None
    per_pair: int | None = None  # the most matches a pair of clubs may play
    expected_rounds: int | None = None
    pairs = sum(comb(size, 2) for size in groups.values())
    if not groups or min(groups.values()) < 2:
        add(ReasonCode.STAGE_WITHOUT_MEMBERS)
    elif stage.expected is None:
        add(ReasonCode.EXPECTED_UNKNOWN)
    elif ambiguous:
        add(ReasonCode.EXPECTED_AMBIGUOUS)
    elif knockout:
        legs = stage.legs or 1
        if stage.expected % legs:
            add(ReasonCode.EXPECTED_MISMATCH)
        else:
            expected, per_pair = stage.expected, legs
    elif stage.expected == 0 or stage.expected % pairs:
        add(ReasonCode.EXPECTED_NOT_ROUND_ROBIN)
    else:
        expected, per_pair = stage.expected, stage.expected // pairs
        if stage.type == StageType.LEAGUE:
            size = len(stage.members)
            expected_rounds = per_pair * (size - 1 if size % 2 == 0 else size)

    if per_pair is not None:
        add(
            ReasonCode.PAIR_OVERPLAYED,
            _over(Counter(frozenset((m.home_participation_id, m.away_participation_id))
                          for m in matches), per_pair),
        )  # fmt: skip
    group = {member.participation_id: member.group_code for member in stage.members}
    members = [
        (m.home_participation_id in group, m.away_participation_id in group) for m in matches
    ]
    add(ReasonCode.MATCH_WITH_NON_MEMBER, sum(not (home and away) for home, away in members))
    if knockout:
        ties = Counter(
            (frozenset((m.home_participation_id, m.away_participation_id)), m.leg) for m in matches
        )
        add(ReasonCode.DUPLICATE_LEG, _over(ties, 1))
    else:
        if per_pair is not None and per_pair % 2 == 0:
            ordered = Counter((m.home_participation_id, m.away_participation_id) for m in matches)
            add(ReasonCode.HOME_AWAY_IMBALANCE, _over(ordered, per_pair // 2))
        if stage.type == StageType.GROUP:
            add(
                ReasonCode.CROSS_GROUP_MATCH,
                sum(
                    home
                    and away
                    and group[m.home_participation_id] != group[m.away_participation_id]
                    for m, (home, away) in zip(matches, members, strict=True)
                ),
            )
        add(ReasonCode.MATCH_WITHOUT_ROUND, sum(m.round_id is None for m in matches))
        appearances = Counter(
            (m.round_id, club)
            for m in matches
            if m.round_id is not None
            for club in (m.home_participation_id, m.away_participation_id)
        )
        add(ReasonCode.CLUB_TWICE_IN_ROUND, _over(appearances, 1))
    if expected_rounds is not None and stage.rounds != expected_rounds:
        add(ReasonCode.ROUND_COUNT_MISMATCH, abs(stage.rounds - expected_rounds))

    fixtures = feature(expected, len(matches))
    scores = feature(expected, sum(m.counted and m.status in _RESULTS for m in matches))
    if expected is not None:
        add(ReasonCode.FIXTURES_EXCEED_EXPECTED, max(fixtures.observed - expected, 0))
        add(ReasonCode.FIXTURES_INCOMPLETE, max(expected - fixtures.observed, 0))
        add(ReasonCode.SCORES_INCOMPLETE, max(expected - scores.observed, 0))
    return StageResult(
        slug=stage.slug, type=stage.type, expected_rounds=expected_rounds, rounds=stage.rounds,
        fixtures=fixtures, scores=scores, reasons=tuple(reasons),
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class SeasonInputs:
    """Everything the season-wide checks need, already counted."""

    completed: bool  # the season's status is ``completed``
    stages: Sequence[StageFacts]
    matches: Sequence[MatchFact]
    structure_issues: int = 0
    unapproved_sources: int = 0  # sources cited by the season not approved for publication
    open_errors: int = 0  # open error issues in the linked ingestion scopes
    quarantined: int = 0
    unpublished: int = 0
    withheld: int = 0  # matches whose current result a source takedown withholds


@dataclass(frozen=True, slots=True)
class Assessment:
    status: CoverageStatus
    ready_for_certification: bool
    reasons: tuple[Reason, ...]
    stages: tuple[StageResult, ...]
    fixtures: Feature
    scores: Feature
    cards_required: bool


def grade(reasons: Sequence[Reason]) -> tuple[CoverageStatus, tuple[Reason, ...], bool]:
    """The status, the ordered reasons (``NOT_CERTIFIED`` added) and readiness."""
    ordered = tuple(sorted([*reasons, Reason(ReasonCode.NOT_CERTIFIED)], key=_sort_key))
    blocked = any(severity(reason.code) == Severity.BLOCKING for reason in ordered)
    status = CoverageStatus.BLOCKED if blocked else CoverageStatus.PARTIAL
    return status, ordered, len(ordered) == 1


def _total(results: Sequence[StageResult], kind: str) -> Feature:
    features = [getattr(result, kind) for result in results]
    known = [f.expected for f in features if f.expected is not None]
    expected = sum(known) if features and len(known) == len(features) else None
    return feature(expected, sum(f.observed for f in features))


def assess(inputs: SeasonInputs) -> Assessment:
    """Check every stage and the season as a whole."""
    shared = Counter(stage.ruleset_id for stage in inputs.stages if stage.expected is not None)
    by_stage: dict[Any, list[MatchFact]] = {stage.id: [] for stage in inputs.stages}
    for match in inputs.matches:
        by_stage.setdefault(match.stage_id, []).append(match)
    results = tuple(
        check_stage(stage, by_stage[stage.id], ambiguous=shared[stage.ruleset_id] > 1)
        for stage in inputs.stages
    )
    cards = any(stage.cards_required for stage in inputs.stages)
    counted = (
        (ReasonCode.STRUCTURE_ISSUE, inputs.structure_issues),
        (ReasonCode.SOURCE_NOT_APPROVED, inputs.unapproved_sources),
        (ReasonCode.OPEN_INGESTION_ERRORS, inputs.open_errors),
        (ReasonCode.QUARANTINED_RECORDS, inputs.quarantined),
        (ReasonCode.RESULTS_WITHHELD, inputs.withheld),
        (ReasonCode.MATCH_WITHOUT_SOURCE, sum(not m.sourced for m in inputs.matches)),
        (ReasonCode.UNPUBLISHED_RECORDS, inputs.unpublished),
    )
    season = [Reason(code, None, count) for code, count in counted if count]
    if not inputs.completed:
        season.append(Reason(ReasonCode.SEASON_NOT_COMPLETED))
    if not inputs.stages:
        season.append(Reason(ReasonCode.SEASON_WITHOUT_STAGES))
    if cards:
        season.append(Reason(ReasonCode.REQUIRED_DATA_NOT_COLLECTED))
    status, reasons, ready = grade([*season, *(r for res in results for r in res.reasons)])
    return Assessment(
        status=status, ready_for_certification=ready, reasons=reasons, stages=results,
        fixtures=_total(results, "fixtures"), scores=_total(results, "scores"),
        cards_required=cards,
    )  # fmt: skip
