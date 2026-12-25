"""Scheduled ingestion settings (ADR-027): off by default, validated without echoing input."""

import json
from typing import Any

import pytest
from pydantic import ValidationError

from futverso.core.config import ScheduledScope
from tests.conftest import SettingsFactory

DEMO = {"source": "futverso-demo", "season_ref": "2032", "file": "futverso-demo-feed-2032.csv"}


def _scope(**changes: str) -> dict[str, str]:
    return {**DEMO, **changes}


def test_the_schedule_is_off_and_empty_by_default(make_settings: SettingsFactory) -> None:
    settings = make_settings()
    assert settings.INGEST_SCHEDULE_ENABLED is False
    assert settings.INGEST_SYNC_SCOPES == []
    assert (settings.INGEST_SYNC_INTERVAL_SECONDS, settings.INGEST_SYNC_MAX_RETRIES) == (900, 3)


def test_scopes_are_parsed_from_json(
    monkeypatch: pytest.MonkeyPatch, make_settings: SettingsFactory
) -> None:
    monkeypatch.setenv("INGEST_SCHEDULE_ENABLED", "true")
    monkeypatch.setenv("INGEST_SYNC_SCOPES", json.dumps([DEMO, _scope(season_ref="2033")]))
    settings = make_settings()
    assert settings.INGEST_SCHEDULE_ENABLED is True
    assert [scope.season_ref for scope in settings.INGEST_SYNC_SCOPES] == ["2032", "2033"]
    assert settings.INGEST_SYNC_SCOPES[0] == ScheduledScope(**DEMO)


@pytest.mark.parametrize(
    "scope",
    [
        _scope(source="Not_A_Slug"),
        _scope(season_ref="-2032"),
        _scope(season_ref="20 32"),
        _scope(file="../futverso-demo-feed-2032.csv"),
        _scope(file="feeds/futverso-demo-feed-2032.csv"),
        _scope(file="/etc/futverso-demo-feed-2032.csv"),
        _scope(file="futverso-demo-feed-2032.txt"),
        {**DEMO, "extra": "x"},
        {"source": "futverso-demo", "season_ref": "2032"},
    ],
)
def test_invalid_scopes_are_refused(make_settings: SettingsFactory, scope: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_settings(INGEST_SYNC_SCOPES=[scope])


def test_scope_count_and_duplicates_are_bounded(make_settings: SettingsFactory) -> None:
    many = [_scope(season_ref=str(2000 + n)) for n in range(21)]
    with pytest.raises(ValidationError):
        make_settings(INGEST_SYNC_SCOPES=many)
    assert len(make_settings(INGEST_SYNC_SCOPES=many[:20]).INGEST_SYNC_SCOPES) == 20
    with pytest.raises(ValidationError, match="more than once"):
        make_settings(INGEST_SYNC_SCOPES=[DEMO, _scope(file="other.csv")])


def test_enabling_the_schedule_needs_a_scope(make_settings: SettingsFactory) -> None:
    with pytest.raises(ValidationError, match="must list at least one scope"):
        make_settings(INGEST_SCHEDULE_ENABLED=True)
    assert make_settings(INGEST_SCHEDULE_ENABLED=True, INGEST_SYNC_SCOPES=[DEMO]).INGEST_SYNC_SCOPES


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("INGEST_SYNC_INTERVAL_SECONDS", 59),
        ("INGEST_SYNC_INTERVAL_SECONDS", 86401),
        ("INGEST_SYNC_MAX_RETRIES", -1),
        ("INGEST_SYNC_MAX_RETRIES", 11),
    ],
)
def test_interval_and_retries_are_bounded(
    make_settings: SettingsFactory, name: str, value: int
) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{name: value})


def test_errors_never_echo_the_input(
    monkeypatch: pytest.MonkeyPatch, make_settings: SettingsFactory
) -> None:
    marker = "zz-secret-marker"
    monkeypatch.setenv("INGEST_SYNC_SCOPES", json.dumps([_scope(file=f"/{marker}/x.csv")]))
    with pytest.raises(ValidationError) as caught:
        make_settings()
    assert marker not in str(caught.value)
    monkeypatch.setenv("INGEST_SYNC_SCOPES", f"[not json {marker}")
    with pytest.raises(Exception) as caught_json:  # noqa: PT011 - pydantic-settings' error type
        make_settings()
    assert marker not in str(caught_json.value)
