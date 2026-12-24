from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from futverso.modules.ingestion.contract import FootballProvider, ProviderMatchDTO
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.matches.models import MatchStatus, TimePrecision

BASE: dict[str, Any] = {
    "external_id": "ext-match-1",
    "competition_ref": "liga-ficticia",
    "season_ref": "2033",
    "home_ref": "ext-club-01",
    "away_ref": "ext-club-02",
    "status": MatchStatus.FINISHED,
    "time_precision": TimePrecision.EXACT,
    "scheduled_at": "2033-04-02T16:00:00-03:00",
    "local_date": "2033-04-02",
    "regular": {"home": 2, "away": 1},
}


def _dto(**changes: Any) -> ProviderMatchDTO:
    return ProviderMatchDTO.model_validate({**BASE, **changes})


def test_a_valid_match_is_normalised_to_utc_and_frozen() -> None:
    match = _dto()
    assert match.scheduled_at == datetime(2033, 4, 2, 19, 0, tzinfo=UTC)
    assert match.local_date == date(2033, 4, 2)
    with pytest.raises(ValidationError):
        match.status = MatchStatus.SCHEDULED  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(ValidationError, match="extra_forbidden"):
        _dto(unexpected="x")


@pytest.mark.parametrize(
    "changes",
    [
        {"away_ref": "ext-club-01"},
        {"time_precision": TimePrecision.DATE_ONLY},
        {"time_precision": TimePrecision.UNKNOWN, "scheduled_at": None},
        {"scheduled_at": None},
        {"status": MatchStatus.SCHEDULED},
        {"status": MatchStatus.POSTPONED, "regular": None, "penalties": {"home": 4, "away": 3}},
        {"regular": None},
        {"status": MatchStatus.AWARDED, "regular": None, "extra_time": {"home": 1, "away": 0}},
        {"penalties": {"home": 3, "away": 3}},
        {"regular": {"home": -1, "away": 0}},
        {"scheduled_at": "2033-04-02T16:00:00"},
        {"leg": 0},
        {"external_id": " ext-match-1"},
        {"external_id": "ext\tmatch"},
        {"external_id": ""},
    ],
)
def test_invalid_matches_are_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _dto(**changes)


def test_kickoff_precisions_and_scoreless_statuses() -> None:
    _dto(time_precision=TimePrecision.DATE_ONLY, scheduled_at=None)
    _dto(time_precision=TimePrecision.UNKNOWN, scheduled_at=None, local_date=None)
    _dto(status=MatchStatus.SCHEDULED, regular=None)
    _dto(status=MatchStatus.AWARDED, regular=None)  # an award without a score is reported
    _dto(extra_time={"home": 1, "away": 0}, penalties={"home": 5, "away": 4})


def test_the_csv_adapter_satisfies_the_protocol(tmp_path: Path) -> None:
    provider: FootballProvider = SyntheticCsvProvider(tmp_path / "x.csv", source_slug="feed")
    assert provider.source_slug == "feed"
