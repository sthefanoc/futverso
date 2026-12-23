"""Fictional catalog test data. Never use real clubs, competitions or regulations.

``ZZ`` is a user-assigned ISO 3166 code (no real country); ``.example`` is reserved by
RFC 2606.
"""

import copy
from typing import Any

COUNTRY = "ZZ"
REGULATION_URI = "https://regulations.example/liga-ficticia/2031.pdf"

_VALID_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "scoring": {"win": 3, "draw": 1, "loss": 0},
    "tie_breakers": ["wins", "goal_difference", "goals_for", "head_to_head", "draw_lots"],
    "direct_encounter": {"scope": "two_clubs_only", "criteria": ["points", "goal_difference"]},
    "group_handling": None,
    "scheduled_games_expected": 38,
    "outcome_slots": [
        {"from_position": 1, "to_position": 1, "type": "champion", "label": "Campeã fictícia"},
        {"from_position": 17, "to_position": 20, "type": "relegation", "label": "Rebaixamento"},
    ],
    "advancement_rules": [],
    "knockout": None,
    "data_requirements": {"head_to_head": ["results", "goals"], "goal_difference": ["goals"]},
}


def valid_config() -> dict[str, Any]:
    """A fresh, valid v1 ruleset configuration (deep copy, safe to mutate)."""
    return copy.deepcopy(_VALID_CONFIG)
