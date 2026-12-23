"""Ruleset configuration schema v1, canonical JSON and checksum (ADR-007).

Every key is required and there are no defaults: a regulation that does not state a rule
is rejected instead of silently falling back to a default ("sem default silencioso").
Optional rules are written explicitly as ``null`` or ``[]``.

v1 is provisional until Stage 04 consumes it. Once ruleset rows exist in a shared
database, any change to this schema means ``schema_version: 2``.
"""

import hashlib
import itertools
import json
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from futverso.core.errors import ValidationErrorItem
from futverso.modules.catalog.errors import InvalidRulesetError

TieBreaker = Literal[
    "wins",
    "goal_difference",
    "goals_for",
    "goals_against",
    "away_goals_for",
    "head_to_head",
    "red_cards",
    "yellow_cards",
    "draw_lots",
]
DirectEncounterCriterion = Literal["points", "goal_difference", "goals_for", "away_goals_for"]
DataRequirement = Literal["results", "goals", "cards"]
OutcomeType = Literal[
    "champion",
    "promotion",
    "promotion_playoff",
    "continental_qualification",
    "relegation",
    "relegation_playoff",
    "other",
]
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"

Points = Annotated[int, Field(ge=0, le=10)]
Position = Annotated[int, Field(ge=1, le=1000)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Scoring(_Strict):
    win: Points
    draw: Points
    loss: Points

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.win > self.draw >= self.loss:
            msg = "points must satisfy win > draw >= loss"
            raise ValueError(msg)
        return self


class DirectEncounter(_Strict):
    scope: Literal["two_clubs_only", "all_tied_clubs"]
    criteria: Annotated[list[DirectEncounterCriterion], Field(min_length=1, max_length=4)]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        if len(set(self.criteria)) != len(self.criteria):
            msg = "direct encounter criteria must be unique"
            raise ValueError(msg)
        return self


class GroupHandling(_Strict):
    scope: Literal["per_group", "combined"]


class _PositionRange(_Strict):
    from_position: Position
    to_position: Position

    @model_validator(mode="after")
    def _range(self) -> Self:
        if self.to_position < self.from_position:
            msg = "to_position must be greater than or equal to from_position"
            raise ValueError(msg)
        return self


class OutcomeSlot(_PositionRange):
    type: OutcomeType
    label: Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]


# ``target_stage_slug`` is resolved against the season's stages by
# ``futverso.modules.catalog.structure.check_structure`` (deferred, not on write). A
# comment, not a docstring: docstrings become OpenAPI descriptions.
class AdvancementRule(_PositionRange):
    target_stage_slug: Annotated[str, Field(pattern=SLUG_PATTERN, max_length=80)]


class Knockout(_Strict):
    legs: Literal[1, 2]
    away_goals: bool
    extra_time: bool
    penalty_shootout: bool


class RulesetConfigV1(_Strict):
    """Competition rules for one edition (or stage), validated before storage."""

    schema_version: Literal[1]
    scoring: Scoring
    tie_breakers: Annotated[list[TieBreaker], Field(min_length=1, max_length=12)]
    direct_encounter: DirectEncounter | None
    group_handling: GroupHandling | None
    scheduled_games_expected: Annotated[int, Field(ge=0, le=10000)] | None
    outcome_slots: Annotated[list[OutcomeSlot], Field(max_length=50)]
    advancement_rules: Annotated[list[AdvancementRule], Field(max_length=50)]
    knockout: Knockout | None
    data_requirements: dict[TieBreaker, Annotated[list[DataRequirement], Field(max_length=3)]]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        tie_breakers = self.tie_breakers
        if len(set(tie_breakers)) != len(tie_breakers):
            msg = "tie_breakers must be unique"
            raise ValueError(msg)
        if "draw_lots" in tie_breakers and tie_breakers[-1] != "draw_lots":
            msg = "draw_lots must be the last tie-breaker"
            raise ValueError(msg)
        if ("head_to_head" in tie_breakers) != (self.direct_encounter is not None):
            msg = "direct_encounter is required exactly when head_to_head is a tie-breaker"
            raise ValueError(msg)
        if not set(self.data_requirements) <= set(tie_breakers):
            msg = "data_requirements keys must be tie-breakers of this ruleset"
            raise ValueError(msg)
        slots = sorted(self.outcome_slots, key=lambda slot: slot.from_position)
        for previous, current in itertools.pairwise(slots):
            if current.from_position <= previous.to_position:
                msg = "outcome_slots must not overlap"
                raise ValueError(msg)
        return self


def parse_ruleset_config(raw: object) -> RulesetConfigV1:
    """Validate a raw configuration (decoded JSON) against v1.

    Raises:
        InvalidRulesetError: with the location, message and type of every failure. The
            submitted values are never included.
    """
    try:
        return RulesetConfigV1.model_validate(raw)
    except ValidationError as exc:
        errors = [
            ValidationErrorItem(loc=list(error["loc"]), msg=error["msg"], type=error["type"])
            for error in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        raise InvalidRulesetError(errors) from None


def canonical_json(config: RulesetConfigV1) -> bytes:
    """Canonical UTF-8 JSON of a validated configuration.

    Sorted keys, no whitespace, list order preserved, strings not Unicode-normalized. The
    schema allows no floats and every key is ASCII, so the output equals RFC 8785 (JCS).
    """
    return json.dumps(
        config.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def ruleset_checksum(config: RulesetConfigV1) -> str:
    """SHA-256 (lowercase hex) of :func:`canonical_json`."""
    return hashlib.sha256(canonical_json(config)).hexdigest()
