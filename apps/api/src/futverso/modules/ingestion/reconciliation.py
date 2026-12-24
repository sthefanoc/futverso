"""Pure reconciliation rules (ADR-023): mapping keys, states and the verdict of a record.

No database access. The service prefetches everything a page needs into a ``Context``;
``evaluate`` then decides each staged record's verdict deterministically. References
resolve only through confirmed mappings: a proposed, rejected or retired mapping never
resolves, and nothing is matched by name.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from futverso.modules.catalog.public import StageContext
from futverso.modules.ingestion.contract import IssueCode, ProviderMatchDTO
from futverso.modules.ingestion.models import ReconcileOutcome
from futverso.modules.matches import public as matches
from futverso.modules.matches.models import MatchStatus
from futverso.modules.provenance.public import MappingEntity, MappingStatus, MappingView

MAX_KEY_LENGTH = 200
SLOT_PREFIX = matches.INGESTION_SLOT_PREFIX
_RESULTS = frozenset({MatchStatus.FINISHED, MatchStatus.AWARDED})
E = MappingEntity

# role -> (entity, DTO field); the order of a reference issue's entries.
ROLES: dict[str, tuple[MappingEntity, str]] = {
    "season": (E.SEASON, "season_ref"),
    "stage": (E.STAGE, "stage_ref"),
    "round": (E.ROUND, "round_ref"),
    "home": (E.CLUB, "home_ref"),
    "away": (E.CLUB, "away_ref"),
    "venue": (E.VENUE, "venue_ref"),
    "match": (E.MATCH, "external_id"),
}


def _escape(component: str) -> str:
    return component.replace("%", "%25").replace("/", "%2F")


def _scoped(*components: str) -> str:
    return "/".join(_escape(component) for component in components)


_ESCAPED = re.compile(r"%(25|2F)")


def unscope_key(key: str) -> list[str]:
    """The components of a scoped mapping key: the inverse of ``_scoped``."""
    return [
        _ESCAPED.sub(lambda found: "%" if found[1] == "25" else "/", part)
        for part in key.split("/")
    ]


def mapping_keys(dto: ProviderMatchDTO) -> tuple[dict[str, str], list[dict[str, str]]]:
    """``role -> mapping key`` and the reference problems found without the database.

    Clubs, venues and matches are keyed by their raw reference; seasons, stages and rounds
    by their scope, ``competition/season[/stage[/round]]`` with ``%`` and ``/`` escaped
    (a round ``r01`` exists in every season). A missing stage is a problem; a missing
    round or venue is not.
    """
    keys: dict[str, str] = {
        "season": _scoped(dto.competition_ref, dto.season_ref),
        "home": dto.home_ref,
        "away": dto.away_ref,
        "match": dto.external_id,
    }
    problems: list[dict[str, str]] = []
    if dto.stage_ref is None:
        problems.append({"entity": E.STAGE, "field": "stage_ref", "mapping": "missing_ref"})
    else:
        keys["stage"] = _scoped(dto.competition_ref, dto.season_ref, dto.stage_ref)
        if dto.round_ref is not None:
            keys["round"] = _scoped(
                dto.competition_ref, dto.season_ref, dto.stage_ref, dto.round_ref
            )
    if dto.venue_ref is not None:
        keys["venue"] = dto.venue_ref
    for role, key in list(keys.items()):
        if len(key) > MAX_KEY_LENGTH:
            entity, ref_field = ROLES[role]
            problems.append({"entity": entity, "field": ref_field, "mapping": "invalid_key"})
            del keys[role]
    return keys, problems


def _score(pair: Any) -> matches.Score | None:
    return None if pair is None else matches.Score(pair.home, pair.away)


def to_state(dto: ProviderMatchDTO, venue_id: uuid.UUID | None) -> matches.MatchState:
    """The state the source reports. An awarded result counts only with a score."""
    return matches.MatchState(
        status=dto.status,
        time_precision=dto.time_precision,
        scheduled_at=dto.scheduled_at,
        local_date=dto.local_date,
        venue_id=venue_id,
        regular=_score(dto.regular),
        extra_time=_score(dto.extra_time),
        penalties=_score(dto.penalties),
        counted=dto.status in _RESULTS and dto.regular is not None,
    )


def merge_state(
    observed: matches.MatchState, current: matches.MatchState, *, venue_given: bool
) -> matches.MatchState:
    """The source owns status, kickoff, scores and ``counted`` (and the venue when it
    names one); ``neutral_venue`` and the note are kept from the current state."""
    return replace(
        observed,
        venue_id=observed.venue_id if venue_given else current.venue_id,
        neutral_venue=current.neutral_venue,
        note=current.note,
    )


def planned_slot(source_id: uuid.UUID, external_id: str) -> str:
    """The deterministic slot a new match gets at publication (28 characters)."""
    digest = hashlib.sha256(f"{source_id}:{external_id}".encode()).hexdigest()
    return SLOT_PREFIX + digest[:24]


@dataclass(frozen=True, slots=True)
class Problem:
    code: IssueCode
    details: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Verdict:
    outcome: ReconcileOutcome
    problems: tuple[Problem, ...] = ()
    match_id: uuid.UUID | None = None
    planned_slot: str | None = None
    stage_id: uuid.UUID | None = None
    expected_version: int | None = None
    state_checksum: str | None = None
    # What publication writes (ADR-024); not stored: approval re-derives it.
    state: matches.MatchState | None = None
    home_participation_id: uuid.UUID | None = None
    away_participation_id: uuid.UUID | None = None
    round_id: uuid.UUID | None = None
    leg: int | None = None


type NaturalKey = tuple[uuid.UUID, uuid.UUID, uuid.UUID, int | None]  # stage, home, away, leg


@dataclass(slots=True)
class Context:
    """Everything ``evaluate`` reads, prefetched by the service for one page."""

    source_id: uuid.UUID
    now: datetime
    mappings: dict[tuple[MappingEntity, str], MappingView] = field(
        default_factory=dict[tuple[MappingEntity, str], MappingView]
    )
    stages: dict[uuid.UUID, StageContext] = field(default_factory=dict[uuid.UUID, StageContext])
    rounds: dict[uuid.UUID, set[uuid.UUID]] = field(default_factory=dict[uuid.UUID, set[uuid.UUID]])
    participations: dict[uuid.UUID, dict[uuid.UUID, uuid.UUID]] = field(
        default_factory=dict[uuid.UUID, dict[uuid.UUID, uuid.UUID]]
    )
    members: dict[uuid.UUID, set[uuid.UUID]] = field(
        default_factory=dict[uuid.UUID, set[uuid.UUID]]
    )
    snapshots: dict[uuid.UUID, matches.MatchSnapshot] = field(
        default_factory=dict[uuid.UUID, matches.MatchSnapshot]
    )
    indexes: dict[uuid.UUID, matches.StageMatchIndex] = field(
        default_factory=dict[uuid.UUID, matches.StageMatchIndex]
    )
    # Natural keys of matches planned as new earlier in this reconciliation.
    planned_keys: set[NaturalKey] = field(default_factory=set[NaturalKey])


def _conflict(code: IssueCode, details: dict[str, Any], **ids: Any) -> Verdict:
    return Verdict(ReconcileOutcome.CONFLICT, (Problem(code, details),), **ids)


def _resolve(dto: ProviderMatchDTO, ctx: Context) -> tuple[dict[str, uuid.UUID], Verdict | None]:
    keys, refs = mapping_keys(dto)
    resolved: dict[str, uuid.UUID] = {}
    for role, key in keys.items():
        entity, ref_field = ROLES[role]
        view = ctx.mappings.get((entity, key))
        if view is None:
            if role != "match":  # an unmapped match is planned as new
                refs.append(
                    {"entity": entity, "field": ref_field, "key": key, "mapping": "missing"}
                )
        elif view.status != MappingStatus.CONFIRMED:
            refs.append({"entity": entity, "field": ref_field, "key": key, "mapping": "proposed"})
        else:
            resolved[role] = view.canonical_id
    if refs:
        problem = Problem(IssueCode.UNRESOLVED_REFERENCES, {"refs": refs})
        return resolved, Verdict(ReconcileOutcome.UNRESOLVED, (problem,))
    return resolved, None


def _inconsistencies(
    resolved: dict[str, uuid.UUID], ctx: Context
) -> tuple[list[dict[str, str]], dict[str, uuid.UUID]]:
    """Catalog consistency of the resolved references, and the participations."""
    found: list[dict[str, str]] = []
    season_id, stage_id = resolved["season"], resolved["stage"]
    stage = ctx.stages.get(stage_id)
    if stage is None or stage.season_id != season_id:
        found.append({"entity": E.STAGE, "field": "stage_ref", "reason": "not_in_season"})
    round_id = resolved.get("round")
    if round_id is not None and round_id not in ctx.rounds.get(stage_id, set()):
        found.append({"entity": E.ROUND, "field": "round_ref", "reason": "not_in_stage"})
    if resolved["home"] == resolved["away"]:
        found.append({"entity": E.CLUB, "field": "away_ref", "reason": "same_club"})
    participations: dict[str, uuid.UUID] = {}
    for side in ("home", "away"):
        participation = ctx.participations.get(season_id, {}).get(resolved[side])
        if participation is None:
            found.append({"entity": E.CLUB, "field": f"{side}_ref", "reason": "not_in_season"})
        elif participation not in ctx.members.get(stage_id, set()):
            found.append({"entity": E.CLUB, "field": f"{side}_ref", "reason": "not_in_stage"})
        else:
            participations[side] = participation
    return found, participations


def _check(
    stage: StageContext,
    dto: ProviderMatchDTO,
    previous: matches.MatchState | None,
    planned: matches.MatchState,
    ctx: Context,
) -> Problem | None:
    try:
        matches.check_observation(stage, dto.leg, previous, planned, ctx.now)
    except matches.InvalidStatusTransitionError:
        current = previous.status if previous is not None else None
        same = current == planned.status
        return Problem(
            IssueCode.STATUS_CONFLICT,
            {
                "rule": "published_result" if same else "status_transition",
                "current_status": current,
                "source_status": planned.status,
            },
        )
    except matches.MatchValidationError as exc:
        return Problem(IssueCode.MATCH_RULE_VIOLATION, {"rule": exc.code})
    return None


def evaluate(dto: ProviderMatchDTO, ctx: Context) -> Verdict:
    """The verdict of one staged record (held records never reach here)."""
    resolved, unresolved = _resolve(dto, ctx)
    if unresolved is not None:
        return unresolved
    found, participations = _inconsistencies(resolved, ctx)
    if found:
        return _conflict(IssueCode.REFERENCE_INCONSISTENT, {"refs": found})
    stage_id = resolved["stage"]
    stage = ctx.stages[stage_id]
    observed = to_state(dto, resolved.get("venue"))
    home, away = participations["home"], participations["away"]
    match_id = resolved.get("match")
    if match_id is not None:
        snapshot = ctx.snapshots.get(match_id)
        if snapshot is None:
            return _conflict(IssueCode.MATCH_IDENTITY_MISMATCH, {"fields": ["match"]})
        identity: dict[str, tuple[object, object]] = {
            "stage": (snapshot.stage_id, stage_id),
            "home": (snapshot.home_participation_id, home),
            "away": (snapshot.away_participation_id, away),
            "leg": (snapshot.leg, dto.leg),
        }
        if "round" in resolved:
            identity["round"] = (snapshot.round_id, resolved["round"])
        mismatched = [name for name, (have, want) in identity.items() if have != want]
        if mismatched:
            return _conflict(
                IssueCode.MATCH_IDENTITY_MISMATCH, {"fields": mismatched}, match_id=match_id
            )
        planned = merge_state(observed, snapshot.state, venue_given=dto.venue_ref is not None)
        checksum = matches.state_checksum(planned)
        if checksum == matches.state_checksum(snapshot.state):
            outcome = ReconcileOutcome.UNCHANGED
        else:
            problem = _check(stage, dto, snapshot.state, planned, ctx)
            if problem is not None:
                return Verdict(ReconcileOutcome.CONFLICT, (problem,), match_id=match_id)
            outcome = ReconcileOutcome.CHANGED
        return Verdict(
            outcome,
            match_id=match_id,
            stage_id=stage_id,
            expected_version=snapshot.version,
            state_checksum=checksum,
            state=planned,
        )
    slot = planned_slot(ctx.source_id, dto.external_id)
    index = ctx.indexes[stage_id]
    natural: NaturalKey = (stage_id, home, away, dto.leg)
    round_id = resolved.get("round")
    checksum = matches.state_checksum(observed)
    owner = index.slots.get(slot)
    own: uuid.UUID | None = None  # a match an interrupted approval created (ADR-024)
    if owner is not None:
        mine = (owner.home_participation_id, owner.away_participation_id, owner.round_id)
        if mine != (home, away, round_id) or owner.leg != dto.leg or owner.checksum != checksum:
            details = {"reason": "slot_taken", "match_id": str(owner.match_id)}
            return _conflict(IssueCode.MATCH_NOT_MAPPED, details)
        own = owner.match_id
    taken = [m for m in index.natural_keys.get((home, away, dto.leg), []) if m != own]
    if taken or natural in ctx.planned_keys:
        return _conflict(IssueCode.MATCH_NOT_MAPPED, {"reason": "natural_key_taken"})
    problem = _check(stage, dto, None, observed, ctx)
    if problem is not None:
        return Verdict(ReconcileOutcome.CONFLICT, (problem,))
    ctx.planned_keys.add(natural)
    return Verdict(
        ReconcileOutcome.NEW,
        planned_slot=slot,
        stage_id=stage_id,
        state_checksum=checksum,
        state=observed,
        home_participation_id=home,
        away_participation_id=away,
        round_id=round_id,
        leg=dto.leg,
    )
