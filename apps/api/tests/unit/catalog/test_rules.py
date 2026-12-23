import json
from collections.abc import Callable
from typing import Any

import pytest

from futverso.modules.catalog.errors import InvalidRulesetError
from futverso.modules.catalog.rules import (
    canonical_json,
    parse_ruleset_config,
    ruleset_checksum,
)
from tests.fixtures.catalog import valid_config

# sha256 of the canonical JSON of valid_config(). Cross-checked once outside Python:
# `jq -cS . canonical.json | tr -d '\n' | sha256sum` gives the same digest.
GOLDEN_CHECKSUM = "df0753a2409f871d3b138ba2d89d4627e8494b084b5cdd68821bc3f68d6deafd"

Mutation = Callable[[dict[str, Any]], None]


def test_valid_config_is_accepted() -> None:
    config = parse_ruleset_config(valid_config())
    assert config.scoring.win == 3
    assert config.tie_breakers[-1] == "draw_lots"


def test_golden_checksum() -> None:
    assert ruleset_checksum(parse_ruleset_config(valid_config())) == GOLDEN_CHECKSUM


def test_canonical_json_ignores_input_key_order() -> None:
    raw = valid_config()
    reordered = json.loads(json.dumps(raw, sort_keys=True))
    reordered = dict(reversed(list(reordered.items())))
    assert canonical_json(parse_ruleset_config(reordered)) == canonical_json(
        parse_ruleset_config(raw)
    )


def test_canonical_json_is_compact_sorted_utf8() -> None:
    data = canonical_json(parse_ruleset_config(valid_config()))
    assert data.startswith(b'{"advancement_rules":[],"data_requirements":')
    assert b" " not in data.replace("Campeã fictícia".encode(), b"")
    assert "Campeã fictícia".encode() in data


def test_list_order_is_significant() -> None:
    raw = valid_config()
    raw["tie_breakers"] = ["goal_difference", "wins", "goals_for", "head_to_head", "draw_lots"]
    assert ruleset_checksum(parse_ruleset_config(raw)) != GOLDEN_CHECKSUM


def _set(path: str, value: object) -> Mutation:
    def mutate(config: dict[str, Any]) -> None:
        *parents, last = path.split(".")
        target: Any = config
        for key in parents:
            target = target[int(key)] if key.isdigit() else target[key]
        target[last] = value

    return mutate


def _delete(key: str) -> Mutation:
    def mutate(config: dict[str, Any]) -> None:
        del config[key]

    return mutate


INVALID: dict[str, Mutation] = {
    "unknown key": _set("surprise", True),
    "missing key": _delete("knockout"),
    "schema version 2": _set("schema_version", 2),
    "float points": _set("scoring.win", 3.0),
    "bool points": _set("scoring.draw", True),
    "string points": _set("scoring.win", "3"),
    "win not above draw": _set("scoring.win", 1),
    "points out of range": _set("scoring.win", 11),
    "duplicate tie-breaker": _set("tie_breakers", ["wins", "wins"]),
    "draw lots not last": _set("tie_breakers", ["draw_lots", "wins"]),
    "unknown tie-breaker": _set("tie_breakers", ["coin_toss"]),
    "empty tie-breakers": _set("tie_breakers", []),
    "head to head without direct encounter": _set("direct_encounter", None),
    "direct encounter without head to head": _set(
        "tie_breakers", ["wins", "goal_difference", "draw_lots"]
    ),
    "overlapping outcome slots": _set("outcome_slots.1.from_position", 1),
    "inverted outcome slot": _set("outcome_slots.0.to_position", 0),
    "data requirement for an unused tie-breaker": _set(
        "data_requirements", {"red_cards": ["cards"]}
    ),
    "bad advancement slug": _set(
        "advancement_rules",
        [{"from_position": 1, "to_position": 4, "target_stage_slug": "Final Stage"}],
    ),
    "tuple instead of list": _set("tie_breakers", ("wins",)),
    "blank outcome label": _set("outcome_slots.0.label", "   "),
    "duplicate direct encounter criteria": _set("direct_encounter.criteria", ["points", "points"]),
    "inverted advancement range": _set(
        "advancement_rules",
        [{"from_position": 4, "to_position": 1, "target_stage_slug": "final"}],
    ),
}


@pytest.mark.parametrize("mutate", INVALID.values(), ids=INVALID.keys())
def test_invalid_configs_are_rejected(mutate: Mutation) -> None:
    raw = valid_config()
    mutate(raw)
    with pytest.raises(InvalidRulesetError) as caught:
        parse_ruleset_config(raw)
    assert caught.value.code == "INVALID_RULESET"
    assert caught.value.errors


def test_non_object_config_is_rejected() -> None:
    with pytest.raises(InvalidRulesetError):
        parse_ruleset_config(["not", "an", "object"])


def test_errors_never_echo_input_values() -> None:
    raw = valid_config()
    raw["outcome_slots"][0]["label"] = "x" * 81
    raw["tie_breakers"] = ["secret-sentinel-value"]
    with pytest.raises(InvalidRulesetError) as caught:
        parse_ruleset_config(raw)
    rendered = json.dumps([error.model_dump() for error in caught.value.errors])
    assert "secret-sentinel-value" not in rendered
    assert "x" * 81 not in rendered
    assert "secret-sentinel-value" not in caught.value.detail
