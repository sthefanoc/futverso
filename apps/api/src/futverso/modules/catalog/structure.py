"""Consistency check of a season's structure against its rulesets (ADR-017).

The check is read-only and deferred: it is not enforced on write, because rulesets are
competition-scoped and reused across seasons, and a target stage is usually created after
the stage that points to it. The admin CLI (02.5) runs it as ``validate-rules``.

:func:`check_structure` is pure (in-memory inputs); the service loads the inputs.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from futverso.modules.catalog.models import StageType
from futverso.modules.catalog.rules import RulesetConfigV1


class StructureIssueCode(StrEnum):
    UNKNOWN_TARGET_STAGE = "UNKNOWN_TARGET_STAGE"
    TARGET_NOT_LATER = "TARGET_NOT_LATER"
    GROUP_STAGE_WITHOUT_GROUP_HANDLING = "GROUP_STAGE_WITHOUT_GROUP_HANDLING"
    KNOCKOUT_STAGE_WITHOUT_KNOCKOUT_RULES = "KNOCKOUT_STAGE_WITHOUT_KNOCKOUT_RULES"
    ADVANCEMENT_BEYOND_MEMBERS = "ADVANCEMENT_BEYOND_MEMBERS"


_DETAILS = {
    StructureIssueCode.UNKNOWN_TARGET_STAGE: (
        "An advancement rule targets a stage that does not exist in this season."
    ),
    StructureIssueCode.TARGET_NOT_LATER: (
        "An advancement rule targets a stage that does not come after its source stage."
    ),
    StructureIssueCode.GROUP_STAGE_WITHOUT_GROUP_HANDLING: (
        "A group stage uses a ruleset without group handling."
    ),
    StructureIssueCode.KNOCKOUT_STAGE_WITHOUT_KNOCKOUT_RULES: (
        "A knockout or playoff stage uses a ruleset without knockout rules."
    ),
    StructureIssueCode.ADVANCEMENT_BEYOND_MEMBERS: (
        "An advancement rule reaches a position beyond the members of the stage or group."
    ),
}
_KNOCKOUT_TYPES = {StageType.KNOCKOUT, StageType.PLAYOFF}


@dataclass(frozen=True, slots=True)
class StageInput:
    """One stage as the check sees it: its effective ruleset and members per group.

    ``members`` maps a group code (``None`` outside group stages) to its member count.
    """

    slug: str
    type: StageType
    sequence: int
    config: RulesetConfigV1
    members: Mapping[str | None, int]


@dataclass(frozen=True, slots=True)
class StructureIssue:
    code: StructureIssueCode
    stage_slug: str
    detail: str


def _issue(code: StructureIssueCode, stage: StageInput) -> StructureIssue:
    return StructureIssue(code=code, stage_slug=stage.slug, detail=_DETAILS[code])


def _ranked_size(stage: StageInput) -> int:
    """Members ranked together: the smallest group when groups rank separately."""
    handling = stage.config.group_handling
    if stage.type == StageType.GROUP and handling is not None and handling.scope == "per_group":
        return min(stage.members.values())
    return sum(stage.members.values())


def check_structure(stages: Sequence[StageInput]) -> list[StructureIssue]:
    """Every inconsistency between the stages of one season and their rulesets.

    Issues are ordered by stage sequence, then by the order of the checks.
    """
    by_slug = {stage.slug: stage for stage in stages}
    issues: list[StructureIssue] = []
    for stage in sorted(stages, key=lambda item: item.sequence):
        config = stage.config
        if stage.type == StageType.GROUP and config.group_handling is None:
            issues.append(_issue(StructureIssueCode.GROUP_STAGE_WITHOUT_GROUP_HANDLING, stage))
        if stage.type in _KNOCKOUT_TYPES and config.knockout is None:
            issues.append(_issue(StructureIssueCode.KNOCKOUT_STAGE_WITHOUT_KNOCKOUT_RULES, stage))
        # A stage without members is not populated yet (for example before a draw): that is
        # incomplete, not inconsistent, so positions are only checked once it has members.
        ranked = _ranked_size(stage) if stage.members else None
        for rule in config.advancement_rules:
            target = by_slug.get(rule.target_stage_slug)
            if target is None:
                issues.append(_issue(StructureIssueCode.UNKNOWN_TARGET_STAGE, stage))
            elif target.sequence <= stage.sequence:
                issues.append(_issue(StructureIssueCode.TARGET_NOT_LATER, stage))
            if ranked is not None and rule.to_position > ranked:
                issues.append(_issue(StructureIssueCode.ADVANCEMENT_BEYOND_MEMBERS, stage))
    return issues
