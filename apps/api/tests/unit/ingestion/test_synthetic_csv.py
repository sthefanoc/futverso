import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest

from futverso.modules.ingestion import synthetic_csv
from futverso.modules.ingestion.contract import (
    Feature,
    InvalidCursorError,
    ProviderSchemaError,
    ProviderUnavailableError,
    StagedItem,
)
from futverso.modules.ingestion.synthetic_csv import HEADER, SyntheticCsvProvider
from futverso.modules.matches.models import MatchStatus, TimePrecision

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ingestion"
LEAGUE = FIXTURES / "synthetic-league-2033.csv"
INVALID = FIXTURES / "synthetic-invalid-rows.csv"


def _provider(path: Path = LEAGUE, page_size: int = 200) -> SyntheticCsvProvider:
    return SyntheticCsvProvider(path, source_slug="feed-ficticio", page_size=page_size)


async def _all(provider: SyntheticCsvProvider, season: str = "2033") -> list[StagedItem]:
    items: list[StagedItem] = []
    cursor: str | None = None
    while True:
        page = await provider.fetch_matches(season, cursor, None)
        items.extend(page.items)
        if (cursor := page.next_cursor) is None:
            return items


async def test_pages_cover_the_file_once_in_order() -> None:
    provider = _provider(page_size=7)
    first = await provider.fetch_matches("2033", None, None)
    assert len(first.items) == 7
    assert first.next_cursor is not None
    assert first.next_cursor.endswith(":7")
    items = await _all(provider)
    assert [item.raw.line for item in items] == list(range(2, 32))
    assert len({item.match.external_id for item in items}) == 30
    assert provider.capabilities().features == {Feature.FIXTURES, Feature.SCORES}


async def test_statuses_kickoffs_and_scores_are_translated() -> None:
    by_id = {item.match.external_id: item.match for item in await _all(_provider())}
    played = by_id["ext-match-2033-r01-m1"]
    assert played.status == MatchStatus.FINISHED
    assert played.regular is not None
    assert played.scheduled_at == datetime(2033, 4, 2, 19, 0, tzinfo=UTC)
    assert played.local_date is not None
    assert played.local_date.isoformat() == "2033-04-02"
    assert by_id["ext-match-2033-r06-m3"].status == MatchStatus.AWARDED
    postponed = by_id["ext-match-2033-r07-m1"]
    assert (postponed.status, postponed.time_precision) == (
        MatchStatus.POSTPONED,
        TimePrecision.UNKNOWN,
    )
    assert by_id["ext-match-2033-r09-m1"].time_precision == TimePrecision.DATE_ONLY
    assert by_id["ext-match-2033-r08-m1"].regular is None


async def test_invalid_rows_are_rejected_without_their_values() -> None:
    page = await _provider(INVALID).fetch_matches("2033", None, None)
    assert [item.match.external_id for item in page.items] == ["ext-match-2033-r01-m1"]
    assert {row.record_ref for row in page.rejected} == {f"line:{n}" for n in range(3, 9)}
    types = {error.type for row in page.rejected for error in row.fields}
    assert {"unknown_status", "greater_than_equal", "kickoff_date_mismatch"} <= types
    dumped = json.dumps([asdict(row) for row in page.rejected])
    for raw in ("BOGUS", "-7", "2033-01-31", "ext-club-05", "bad-"):
        assert raw not in dumped
    assert len(await _all(_provider(INVALID), season="2034")) == 1


async def test_a_cursor_from_another_file_or_tampered_is_refused(tmp_path: Path) -> None:
    cursor = (await _provider(page_size=5).fetch_matches("2033", None, None)).next_cursor
    changed = tmp_path / "changed.csv"
    changed.write_text(LEAGUE.read_text(encoding="utf-8").replace("FT", "NS", 1), "utf-8")
    for provider, value in [
        (_provider(changed), cursor),
        (_provider(), "v1:0000000000000000:5"),
        (_provider(), "v2:anything"),
        (_provider(), f"{(cursor or '')[:-1]}99"),
    ]:
        with pytest.raises(InvalidCursorError):
            await provider.fetch_matches("2033", value, None)


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (b"a,b\n", ProviderSchemaError),
        (b"\xff\xfe" + ",".join(HEADER).encode() + b"\n", ProviderSchemaError),
        (",".join(HEADER).encode() + b"\nonly,three,cells\n", ProviderSchemaError),
        (",".join(HEADER).encode() + b'\n"unterminated\n', ProviderSchemaError),
    ],
)
async def test_malformed_files_are_fatal(tmp_path: Path, content: bytes, error: type) -> None:
    path = tmp_path / "file.csv"
    path.write_bytes(content)
    with pytest.raises(error):
        await _provider(path).fetch_matches("2033", None, None)


async def test_limits_bom_and_missing_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bom = tmp_path / "bom.csv"
    bom.write_bytes(b"\xef\xbb\xbf" + LEAGUE.read_bytes())
    assert len(await _all(_provider(bom))) == 30
    with pytest.raises(ProviderUnavailableError):
        await _provider(tmp_path / "missing.csv").fetch_matches("2033", None, None)
    monkeypatch.setattr(synthetic_csv, "MAX_ROWS", 10)
    with pytest.raises(ProviderSchemaError, match="too many rows"):
        await _provider().fetch_matches("2033", None, None)
    monkeypatch.setattr(synthetic_csv, "MAX_FILE_BYTES", 100)
    with pytest.raises(ProviderSchemaError, match="too large"):
        await _provider().list_competitions()


async def test_competitions_seasons_and_construction() -> None:
    assert [c.external_id for c in await _provider().list_competitions()] == [
        "liga-ficticia-ingestao"
    ]
    seasons = await _provider(INVALID).list_seasons("liga-ficticia-ingestao")
    assert [s.label for s in seasons] == ["2033", "2034"]
    with pytest.raises(ValueError, match="slug"):
        SyntheticCsvProvider(LEAGUE, source_slug="Not A Slug")
    with pytest.raises(ValueError, match="page size"):
        SyntheticCsvProvider(LEAGUE, source_slug="feed", page_size=0)


@pytest.mark.parametrize(
    ("changes", "kind"),
    [
        ({"local_date": "2033-02-30"}, "date_parsing"),
        ({"kickoff_at": "sábado"}, "datetime_parsing"),
        ({"kickoff_at": "2033-04-02T16:00:00"}, "timezone_aware"),
        ({"away_goals": ""}, "score_incomplete"),
    ],
)
async def test_row_level_errors(tmp_path: Path, changes: dict[str, str], kind: str) -> None:
    lines = LEAGUE.read_text(encoding="utf-8").splitlines()
    row = dict(zip(HEADER, lines[1].split(","), strict=True)) | changes
    path = tmp_path / "row.csv"
    path.write_text(f"{lines[0]}\n{','.join(row[key] for key in HEADER)}\n", encoding="utf-8")
    page = await _provider(path).fetch_matches("2033", None, None)
    assert [error.type for rejected in page.rejected for error in rejected.fields] == [kind]
