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


# Competition structure (02.2a). Club and round counts are data: a league of ``clubs``
# clubs plays ``round_robin_rounds(clubs)`` rounds. These formulas live in tests only.


def round_robin_rounds(clubs: int, legs: int = 2) -> int:
    """Rounds of a round robin with ``legs`` meetings per pair (even ``clubs``)."""
    return legs * (clubs - 1)


def league_config(clubs: int, relegated: int = 4) -> dict[str, Any]:
    """A double round robin league of ``clubs`` clubs: champion and bottom ``relegated``."""
    config = valid_config()
    config["scheduled_games_expected"] = clubs * (clubs - 1)
    config["outcome_slots"] = [
        {"from_position": 1, "to_position": 1, "type": "champion", "label": "Campeã fictícia"},
        {
            "from_position": clubs - relegated + 1,
            "to_position": clubs,
            "type": "relegation",
            "label": "Rebaixamento",
        },
    ]
    return config


def group_config(target_stage_slug: str, advance: int = 2) -> dict[str, Any]:
    """A group stage ranked per group; the top ``advance`` of each group go on."""
    config = valid_config()
    config["group_handling"] = {"scope": "per_group"}
    config["scheduled_games_expected"] = None
    config["outcome_slots"] = []
    config["advancement_rules"] = [
        {"from_position": 1, "to_position": advance, "target_stage_slug": target_stage_slug}
    ]
    return config


def knockout_config(legs: int) -> dict[str, Any]:
    """A knockout stage with ``legs`` legs per tie, extra time and penalties."""
    config = valid_config()
    config["scheduled_games_expected"] = None
    config["outcome_slots"] = []
    config["knockout"] = {
        "legs": legs,
        "away_goals": False,
        "extra_time": True,
        "penalty_shootout": True,
    }
    return config
