"""The pure structure check on in-memory inputs (no database)."""

from collections.abc import Mapping
from typing import Any

import pytest

from futverso.modules.catalog.models import StageType
from futverso.modules.catalog.rules import parse_ruleset_config
from futverso.modules.catalog.structure import (
    StageInput,
    StructureIssueCode,
    check_structure,
)
from tests.fixtures.catalog import group_config, knockout_config, league_config, valid_config


def _stage(
    slug: str,
    stage_type: StageType,
    sequence: int,
    config: dict[str, Any],
    members: Mapping[str | None, int],
) -> StageInput:
    return StageInput(
        slug=slug,
        type=stage_type,
        sequence=sequence,
        config=parse_ruleset_config(config),
        members=members,
    )


def _cup(groups: Mapping[str | None, int] | None = None) -> list[StageInput]:
    return [
        _stage(
            "fase-de-grupos",
            StageType.GROUP,
            1,
            group_config("quartas-de-final"),
            groups or {"A": 4, "B": 4, "C": 4, "D": 4},
        ),
        _stage("quartas-de-final", StageType.KNOCKOUT, 2, knockout_config(2), {None: 8}),
        _stage("final", StageType.KNOCKOUT, 3, knockout_config(1), {None: 2}),
    ]


def test_consistent_cup_has_no_issues() -> None:
    assert check_structure(_cup()) == []


@pytest.mark.parametrize("clubs", [24, 22, 20])
def test_plain_league_has_no_issues(clubs: int) -> None:
    league = _stage("liga", StageType.LEAGUE, 1, league_config(clubs), {None: clubs})
    assert check_structure([league]) == []


def test_unknown_target_stage() -> None:
    stages = [s for s in _cup() if s.slug != "quartas-de-final"]
    issues = check_structure(stages)
    assert [(i.code, i.stage_slug) for i in issues] == [
        (StructureIssueCode.UNKNOWN_TARGET_STAGE, "fase-de-grupos")
    ]


def test_target_must_come_later() -> None:
    config = knockout_config(1)
    config["advancement_rules"] = [
        {"from_position": 1, "to_position": 1, "target_stage_slug": "fase-de-grupos"}
    ]
    stages = [*_cup()[:2], _stage("final", StageType.KNOCKOUT, 3, config, {None: 2})]
    assert [i.code for i in check_structure(stages)] == [StructureIssueCode.TARGET_NOT_LATER]


def test_group_stage_needs_group_handling() -> None:
    stage = _stage("grupos", StageType.GROUP, 1, valid_config(), {"A": 4})
    assert [i.code for i in check_structure([stage])] == [
        StructureIssueCode.GROUP_STAGE_WITHOUT_GROUP_HANDLING
    ]


@pytest.mark.parametrize("stage_type", [StageType.KNOCKOUT, StageType.PLAYOFF])
def test_knockout_stage_needs_knockout_rules(stage_type: StageType) -> None:
    stage = _stage("mata-mata", stage_type, 1, valid_config(), {None: 8})
    assert [i.code for i in check_structure([stage])] == [
        StructureIssueCode.KNOCKOUT_STAGE_WITHOUT_KNOCKOUT_RULES
    ]


def test_advancement_beyond_the_smallest_group() -> None:
    issues = check_structure(_cup({"A": 4, "B": 4, "C": 4, "D": 1}))
    assert [i.code for i in issues] == [StructureIssueCode.ADVANCEMENT_BEYOND_MEMBERS]


def test_combined_groups_rank_every_member_together() -> None:
    config = group_config("quartas-de-final", advance=8)
    config["group_handling"] = {"scope": "combined"}
    stages = _cup()
    stages[0] = _stage("fase-de-grupos", StageType.GROUP, 1, config, {"A": 3, "B": 3, "C": 3})
    assert check_structure(stages) == []
    config = group_config("quartas-de-final", advance=10)
    config["group_handling"] = {"scope": "combined"}
    stages[0] = _stage("fase-de-grupos", StageType.GROUP, 1, config, {"A": 3, "B": 3, "C": 3})
    assert [i.code for i in check_structure(stages)] == [
        StructureIssueCode.ADVANCEMENT_BEYOND_MEMBERS
    ]


def test_stage_without_members_is_not_checked_for_positions() -> None:
    """Before a draw a stage has no members: incomplete, not inconsistent (review item 1)."""
    stages = _cup()
    stages[0] = _stage("fase-de-grupos", StageType.GROUP, 1, group_config("quartas-de-final"), {})
    assert check_structure(stages) == []
    # Target checks still apply to an empty stage.
    stages[0] = _stage("fase-de-grupos", StageType.GROUP, 1, group_config("inexistente"), {})
    assert [i.code for i in check_structure(stages)] == [StructureIssueCode.UNKNOWN_TARGET_STAGE]


def test_issue_details_are_fixed_text() -> None:
    issues = check_structure([_stage("grupos-x", StageType.GROUP, 1, valid_config(), {})])
    assert all("grupos-x" not in issue.detail for issue in issues)
    assert issues[0].stage_slug == "grupos-x"
