"""Pure reconciliation rules (03.3a, ADR-023): keys, states and every verdict."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from futverso.modules.catalog.models import StageType
from futverso.modules.catalog.public import StageContext
from futverso.modules.ingestion.contract import IssueCode, ProviderMatchDTO
from futverso.modules.ingestion.models import ReconcileOutcome as Outcome
from futverso.modules.ingestion.reconciliation import (
    MAX_KEY_LENGTH,
    Context,
    _scoped,  # pyright: ignore[reportPrivateUsage]
    evaluate,
    mapping_keys,
    merge_state,
    planned_slot,
    to_state,
    unscope_key,
)
from futverso.modules.matches.models import MatchStatus, TimePrecision
from futverso.modules.matches.public import (
    MatchSnapshot,
    SlotOwner,
    StageMatchIndex,
    state_checksum,
)
from futverso.modules.provenance.public import MappingEntity, MappingStatus, MappingView
from tests.unit.ingestion.test_contract import BASE

SOURCE = uuid.UUID(int=1)
NOW = datetime(2033, 6, 1, 12, tzinfo=UTC)
SEASON, STAGE, ROUND, OTHER_ROUND = (uuid.UUID(int=n) for n in (10, 11, 12, 13))
HOME, AWAY, VENUE, MATCH = (uuid.UUID(int=n) for n in (20, 21, 22, 30))
HOME_P, AWAY_P = uuid.UUID(int=40), uuid.UUID(int=41)


def _dto(**changes: Any) -> ProviderMatchDTO:
    return ProviderMatchDTO.model_validate(
        {**BASE, "stage_ref": "pontos-corridos", "round_ref": "r01", **changes}
    )


def _mappings(**status: MappingStatus) -> dict[tuple[MappingEntity, str], MappingView]:
    stage = "liga-ficticia/2033/pontos-corridos"
    ids = {
        (MappingEntity.SEASON, "liga-ficticia/2033"): SEASON,
        (MappingEntity.STAGE, stage): STAGE,
        (MappingEntity.ROUND, f"{stage}/r01"): ROUND,
        (MappingEntity.CLUB, "ext-club-01"): HOME,
        (MappingEntity.CLUB, "ext-club-02"): AWAY,
        (MappingEntity.VENUE, "estadio-1"): VENUE,
    }
    return {
        key: MappingView(id_, status.get(key[1], MappingStatus.CONFIRMED))
        for key, id_ in ids.items()
    }


def _ctx(**changes: Any) -> Context:
    ctx = Context(
        source_id=SOURCE,
        now=NOW,
        mappings=_mappings(),
        stages={STAGE: StageContext(STAGE, SEASON, StageType.LEAGUE, None)},
        rounds={STAGE: {ROUND}},
        participations={SEASON: {HOME: HOME_P, AWAY: AWAY_P}},
        members={STAGE: {HOME_P, AWAY_P}},
        indexes={STAGE: StageMatchIndex({}, {})},
    )
    for name, value in changes.items():
        setattr(ctx, name, value)
    return ctx


def _published(dto: ProviderMatchDTO, **changes: Any) -> tuple[Context, MatchSnapshot]:
    """A context where ``dto``'s match is mapped and published as the source reports it."""
    ctx = _ctx()
    ctx.mappings[(MappingEntity.MATCH, dto.external_id)] = MappingView(
        MATCH, MappingStatus.CONFIRMED
    )
    snapshot = MatchSnapshot(
        id=MATCH, stage_id=STAGE, round_id=ROUND, home_participation_id=HOME_P,
        away_participation_id=AWAY_P, leg=None, slot="ing-x", version=2,
        state=to_state(dto, None),
    )  # fmt: skip
    snapshot = replace(snapshot, **changes)
    ctx.snapshots[MATCH] = snapshot
    return ctx, snapshot


@pytest.mark.parametrize(
    "components", [["liga/50%", "2033"], ["%2F", "%25/x"], ["a"], ["liga", "2033", "r01"]]
)
def test_unscope_key_inverts_the_scoping(components: list[str]) -> None:
    assert unscope_key(_scoped(*components)) == components


def test_scoped_keys_escape_their_separator_and_have_a_length_limit() -> None:
    keys, problems = mapping_keys(_dto(competition_ref="liga/50%", venue_ref="estadio-1"))
    assert keys == {
        "season": "liga%2F50%25/2033",
        "stage": "liga%2F50%25/2033/pontos-corridos",
        "round": "liga%2F50%25/2033/pontos-corridos/r01",
        "home": "ext-club-01",
        "away": "ext-club-02",
        "match": "ext-match-1",
        "venue": "estadio-1",
    }
    assert problems == []
    keys, problems = mapping_keys(_dto(stage_ref=None, round_ref=None))
    assert set(keys) == {"season", "home", "away", "match"}
    assert problems == [{"entity": "stage", "field": "stage_ref", "mapping": "missing_ref"}]
    long_ref = "r" * (MAX_KEY_LENGTH - 10)  # fits alone, not scoped
    keys, problems = mapping_keys(_dto(round_ref=long_ref))
    assert "round" not in keys
    assert problems == [{"entity": "round", "field": "round_ref", "mapping": "invalid_key"}]


def test_states_count_only_scored_results_and_keep_editorial_fields() -> None:
    assert to_state(_dto(), VENUE).counted is True
    awarded = _dto(status=MatchStatus.AWARDED, regular=None)
    assert to_state(awarded, None).counted is False
    scheduled = to_state(_dto(status=MatchStatus.SCHEDULED, regular=None), None)
    assert (scheduled.counted, scheduled.regular) == (False, None)
    current = replace(to_state(_dto(), VENUE), neutral_venue=True, note="Fictional note")
    merged = merge_state(to_state(_dto(), None), current, venue_given=False)
    assert (merged.venue_id, merged.neutral_venue, merged.note) == (VENUE, True, "Fictional note")
    assert merge_state(to_state(_dto(), None), current, venue_given=True).venue_id is None


def test_planned_slots_are_deterministic_and_short() -> None:
    slot = planned_slot(SOURCE, "ext-match-1")
    assert slot == planned_slot(SOURCE, "ext-match-1")
    assert slot != planned_slot(uuid.UUID(int=2), "ext-match-1")
    assert (len(slot), slot[:4]) == (28, "ing-")


def test_a_resolved_unmapped_match_is_planned_once_per_natural_key() -> None:
    ctx = _ctx()
    verdict = evaluate(_dto(), ctx)
    assert verdict.outcome == Outcome.NEW
    assert verdict.planned_slot == planned_slot(SOURCE, "ext-match-1")
    assert verdict.state_checksum == state_checksum(to_state(_dto(), None))
    assert (verdict.stage_id, verdict.match_id, verdict.expected_version) == (STAGE, None, None)
    second = evaluate(_dto(external_id="ext-match-2"), ctx)  # the same fixture again
    assert second.outcome == Outcome.CONFLICT
    assert second.problems[0].details == {"reason": "natural_key_taken"}


def _owned(**changes: Any) -> StageMatchIndex:
    """The planned slot of ``ext-match-1`` taken by ``MATCH`` (as an approval writes it)."""
    owner = SlotOwner(MATCH, HOME_P, AWAY_P, ROUND, None, state_checksum(to_state(_dto(), None)))
    slot = planned_slot(SOURCE, "ext-match-1")
    return StageMatchIndex({slot: replace(owner, **changes)}, {(HOME_P, AWAY_P, None): [MATCH]})


@pytest.mark.parametrize(
    ("index", "details"),
    [
        (_owned(round_id=OTHER_ROUND), {"reason": "slot_taken", "match_id": str(MATCH)}),
        (_owned(checksum="0" * 64), {"reason": "slot_taken", "match_id": str(MATCH)}),
        (StageMatchIndex({}, {(HOME_P, AWAY_P, None): [MATCH]}), {"reason": "natural_key_taken"}),
    ],
)
def test_an_existing_unmapped_match_is_never_attached(
    index: StageMatchIndex, details: dict[str, str]
) -> None:
    verdict = evaluate(_dto(), _ctx(indexes={STAGE: index}))
    assert (verdict.outcome, verdict.problems[0].code) == (
        Outcome.CONFLICT,
        IssueCode.MATCH_NOT_MAPPED,
    )
    assert verdict.problems[0].details == details


def test_the_match_an_interrupted_approval_created_is_still_new() -> None:
    """ADR-024: the planned slot holds the very match this record describes."""
    verdict = evaluate(_dto(), _ctx(indexes={STAGE: _owned()}))
    assert (verdict.outcome, verdict.planned_slot) == (
        Outcome.NEW,
        planned_slot(SOURCE, "ext-match-1"),
    )
    assert (verdict.home_participation_id, verdict.round_id, verdict.leg) == (HOME_P, ROUND, None)


def test_missing_and_proposed_references_are_unresolved() -> None:
    ctx = _ctx(mappings=_mappings(**{"ext-club-02": MappingStatus.PROPOSED}))
    del ctx.mappings[(MappingEntity.SEASON, "liga-ficticia/2033")]
    verdict = evaluate(_dto(venue_ref="estadio-9"), ctx)
    assert verdict.outcome == Outcome.UNRESOLVED
    assert verdict.problems[0].code == IssueCode.UNRESOLVED_REFERENCES
    assert verdict.problems[0].details["refs"] == [
        {"entity": "season", "field": "season_ref", "key": "liga-ficticia/2033",
         "mapping": "missing"},
        {"entity": "club", "field": "away_ref", "key": "ext-club-02", "mapping": "proposed"},
        {"entity": "venue", "field": "venue_ref", "key": "estadio-9", "mapping": "missing"},
    ]  # fmt: skip
    proposed_match = _ctx()
    proposed_match.mappings[(MappingEntity.MATCH, "ext-match-1")] = MappingView(
        MATCH, MappingStatus.PROPOSED
    )
    assert evaluate(_dto(), proposed_match).outcome == Outcome.UNRESOLVED
    no_stage = evaluate(_dto(stage_ref=None, round_ref=None), _ctx())
    assert no_stage.problems[0].details["refs"][0]["mapping"] == "missing_ref"


def test_references_must_agree_with_the_catalog() -> None:
    ctx = _ctx(
        stages={STAGE: StageContext(STAGE, uuid.UUID(int=99), StageType.LEAGUE, None)},
        rounds={STAGE: {OTHER_ROUND}},
        participations={SEASON: {HOME: HOME_P}},
        members={STAGE: set()},
    )
    verdict = evaluate(_dto(), ctx)
    assert (verdict.outcome, verdict.problems[0].code) == (
        Outcome.CONFLICT,
        IssueCode.REFERENCE_INCONSISTENT,
    )
    assert [(r["field"], r["reason"]) for r in verdict.problems[0].details["refs"]] == [
        ("stage_ref", "not_in_season"),
        ("round_ref", "not_in_stage"),
        ("home_ref", "not_in_stage"),
        ("away_ref", "not_in_season"),
    ]
    same = _ctx()
    same.mappings[(MappingEntity.CLUB, "ext-club-02")] = MappingView(HOME, MappingStatus.CONFIRMED)
    refs = evaluate(_dto(), same).problems[0].details["refs"]
    assert {"entity": "club", "field": "away_ref", "reason": "same_club"} in refs


def test_a_mapped_match_is_unchanged_changed_or_in_conflict() -> None:
    dto = _dto(venue_ref="estadio-1")
    ctx, _ = _published(dto, state=replace(to_state(dto, VENUE), note="Kept"))
    unchanged = evaluate(dto, ctx)
    assert (unchanged.outcome, unchanged.match_id, unchanged.expected_version) == (
        Outcome.UNCHANGED,
        MATCH,
        2,
    )
    scheduled = _dto(status=MatchStatus.SCHEDULED, regular=None)
    ctx, _ = _published(dto, state=to_state(scheduled, None))
    changed = evaluate(dto, ctx)
    assert (changed.outcome, changed.expected_version) == (Outcome.CHANGED, 2)
    assert changed.state_checksum != state_checksum(to_state(scheduled, None))

    ctx, _ = _published(dto)  # a published result never changes through ingestion
    conflict = evaluate(_dto(venue_ref="estadio-1", regular={"home": 0, "away": 0}), ctx)
    assert (conflict.outcome, conflict.match_id, conflict.expected_version) == (
        Outcome.CONFLICT,
        MATCH,
        None,
    )
    assert conflict.problems[0].details == {
        "rule": "published_result", "current_status": "finished", "source_status": "finished"
    }  # fmt: skip


def test_a_mapped_match_must_keep_its_identity() -> None:
    dto = _dto()
    ctx, _ = _published(dto, home_participation_id=AWAY_P, round_id=OTHER_ROUND)
    verdict = evaluate(dto, ctx)
    assert verdict.problems[0].code == IssueCode.MATCH_IDENTITY_MISMATCH
    assert verdict.problems[0].details == {"fields": ["home", "round"]}
    assert verdict.match_id == MATCH
    ctx.snapshots.clear()  # the mapped match is gone
    gone = evaluate(dto, ctx)
    assert (gone.problems[0].details, gone.match_id) == ({"fields": ["match"]}, None)


def test_match_rules_apply_to_new_matches() -> None:
    verdict = evaluate(_dto(extra_time={"home": 1, "away": 0}), _ctx())
    assert (verdict.outcome, verdict.problems[0].code) == (
        Outcome.CONFLICT,
        IssueCode.MATCH_RULE_VIOLATION,
    )
    assert verdict.problems[0].details == {"rule": "INVALID_SCORE"}
    future = _dto(
        status=MatchStatus.SCHEDULED, regular=None, time_precision=TimePrecision.DATE_ONLY,
        scheduled_at=None, local_date="2033-07-01",
    )  # fmt: skip
    assert evaluate(future, _ctx()).outcome == Outcome.NEW
