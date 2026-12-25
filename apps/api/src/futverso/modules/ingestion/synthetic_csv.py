"""A provider over a local CSV file of fictional matches (synthetic data only, ADR-022).

It never opens a network connection. The cursor is bound to the file's digest, so a file
that changed between a failed run and its resume is detected (``INVALID_CURSOR``) instead
of silently skipping or repeating rows.
"""

import csv
import hashlib
import io
import re
from datetime import date, datetime
from pathlib import Path

from pydantic import ValidationError

from futverso.modules.ingestion.contract import (
    Coverage,
    Feature,
    FieldError,
    InvalidCursorError,
    IssueCode,
    Page,
    ProviderCompetitionDTO,
    ProviderMatchDTO,
    ProviderSchemaError,
    ProviderSeasonDTO,
    ProviderUnavailableError,
    RawRecord,
    RejectedRow,
    StagedItem,
)
from futverso.modules.matches.models import MatchStatus, TimePrecision

HEADER = (
    "external_id", "competition_ref", "season_ref", "stage_ref", "round_ref", "leg",
    "home_ref", "away_ref", "status", "kickoff_at", "local_date", "venue_ref",
    "home_goals", "away_goals", "home_et_goals", "away_et_goals", "home_pens", "away_pens",
    "updated_at",
)  # fmt: skip
# The fictional feed's status codes.
STATUSES = {
    "NS": MatchStatus.SCHEDULED,
    "LIVE": MatchStatus.LIVE,
    "SUSP": MatchStatus.SUSPENDED,
    "PST": MatchStatus.POSTPONED,
    "CANC": MatchStatus.CANCELLED,
    "FT": MatchStatus.FINISHED,
    "AWD": MatchStatus.AWARDED,
    "ABD": MatchStatus.ABANDONED,
}
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50_000
MAX_CELL_CHARS = 4096
MAX_PAGE_SIZE = 500
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_CURSOR = re.compile(r"v1:([0-9a-f]{16}):(0|[1-9][0-9]{0,6})")
_SCORES = {
    "regular": ("home_goals", "away_goals"),
    "extra_time": ("home_et_goals", "away_et_goals"),
    "penalties": ("home_pens", "away_pens"),
}


class RowError(Exception):
    def __init__(self, loc: str, kind: str) -> None:
        super().__init__(kind)
        self.error = FieldError(loc=loc, type=kind)


def _kickoff(row: dict[str, str | None]) -> dict[str, object]:
    """``kickoff_at`` carries its UTC offset; its local date is the offset-local date."""
    raw_at, raw_date = row["kickoff_at"], row["local_date"]
    try:
        local = date.fromisoformat(raw_date) if raw_date else None
    except ValueError:
        raise RowError("local_date", "date_parsing") from None
    if raw_at is None:
        precision = TimePrecision.DATE_ONLY if local else TimePrecision.UNKNOWN
        return {"time_precision": precision, "scheduled_at": None, "local_date": local}
    try:
        at = datetime.fromisoformat(raw_at)
    except ValueError:
        raise RowError("kickoff_at", "datetime_parsing") from None
    if at.utcoffset() is None:
        raise RowError("kickoff_at", "timezone_aware")
    if local is not None and local != at.date():
        raise RowError("local_date", "kickoff_date_mismatch")
    return {"time_precision": TimePrecision.EXACT, "scheduled_at": at, "local_date": at.date()}


def _score(row: dict[str, str | None], name: str) -> dict[str, str | None] | None:
    home, away = (row[column] for column in _SCORES[name])
    if home is None and away is None:
        return None
    if home is None or away is None:
        raise RowError(name, "score_incomplete")
    return {"home": home, "away": away}


def row_to_match(row: dict[str, str | None]) -> ProviderMatchDTO:
    status = STATUSES.get(row["status"] or "")
    if status is None:
        raise RowError("status", "unknown_status")
    return ProviderMatchDTO.model_validate(
        {
            **{key: row[key] for key in ("external_id", "competition_ref", "season_ref")},
            **{key: row[key] for key in ("stage_ref", "round_ref", "leg", "venue_ref")},
            "home_ref": row["home_ref"],
            "away_ref": row["away_ref"],
            "status": status,
            **_kickoff(row),
            **{name: _score(row, name) for name in _SCORES},
            "source_updated_at": row["updated_at"],
        }
    )


def rejected_row(record_ref: str, errors: list[FieldError]) -> RejectedRow:
    return RejectedRow(record_ref=record_ref, code=IssueCode.INVALID_RECORD, fields=tuple(errors))


def field_errors(exc: ValidationError) -> list[FieldError]:
    # ``loc`` and ``type`` only: Pydantic's ``input`` and ``msg`` can echo the value.
    return [
        FieldError(loc=".".join(str(part) for part in error["loc"]) or "match", type=error["type"])
        for error in exc.errors(include_input=False, include_url=False)
    ]


class SyntheticCsvProvider:
    """``FootballProvider`` over a fictional CSV file (see ``HEADER``)."""

    def __init__(self, path: Path, *, source_slug: str, page_size: int = 200) -> None:
        if _SLUG.fullmatch(source_slug) is None:
            raise ValueError("invalid source slug")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("invalid page size")
        self._path = path
        self._slug = source_slug
        self._page_size = page_size

    @property
    def source_slug(self) -> str:
        return self._slug

    @property
    def synthetic(self) -> bool:
        return True

    def capabilities(self) -> Coverage:
        return Coverage(
            features=frozenset({Feature.FIXTURES, Feature.SCORES}),
            supports_updated_since=False,
            max_page_size=MAX_PAGE_SIZE,
        )

    def _read(self) -> tuple[str, list[dict[str, str | None]]]:
        try:
            if self._path.stat().st_size > MAX_FILE_BYTES:
                raise ProviderSchemaError("The file is too large.")
            content = self._path.read_bytes()
        except OSError:
            raise ProviderUnavailableError("The file cannot be read.") from None
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ProviderSchemaError("The file is not UTF-8.") from None
        try:
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            if tuple(next(reader, ())) != HEADER:
                raise ProviderSchemaError("The file header is not the expected one.")
            rows: list[dict[str, str | None]] = []
            for cells in reader:
                if len(rows) >= MAX_ROWS:
                    raise ProviderSchemaError("The file has too many rows.")
                if len(cells) != len(HEADER) or any(len(c) > MAX_CELL_CHARS for c in cells):
                    raise ProviderSchemaError("A row does not have the expected shape.")
                rows.append({key: cell or None for key, cell in zip(HEADER, cells, strict=True)})
        except csv.Error:
            raise ProviderSchemaError("The file is not valid CSV.") from None
        return hashlib.sha256(content).hexdigest()[:16], rows

    async def list_competitions(self) -> list[ProviderCompetitionDTO]:
        _, rows = self._read()
        refs = sorted({ref for row in rows if (ref := row["competition_ref"])})
        return [ProviderCompetitionDTO(external_id=ref, name=ref) for ref in refs]

    async def list_seasons(self, competition_ref: str) -> list[ProviderSeasonDTO]:
        _, rows = self._read()
        refs = sorted(
            {
                ref
                for r in rows
                if r["competition_ref"] == competition_ref and (ref := r["season_ref"])
            }
        )
        return [
            ProviderSeasonDTO(external_id=ref, competition_ref=competition_ref, label=ref)
            for ref in refs
        ]

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        """One page of ``page_size`` file rows from ``cursor``. ``updated_since`` is
        ignored (a full resync; the run service skips unchanged records)."""
        del updated_since
        digest, rows = self._read()
        offset = 0
        if cursor is not None:
            parsed = _CURSOR.fullmatch(cursor)
            if parsed is None or parsed[1] != digest or int(parsed[2]) > len(rows):
                raise InvalidCursorError("The cursor does not belong to this file.")
            offset = int(parsed[2])
        end = min(offset + self._page_size, len(rows))
        items: list[StagedItem] = []
        rejected: list[RejectedRow] = []
        for index in range(offset, end):
            row, line = rows[index], index + 2  # line 1 is the header
            if row["season_ref"] != season_ref:
                continue
            try:
                match = row_to_match(row)
            except RowError as exc:
                rejected.append(rejected_row(f"line:{line}", [exc.error]))
                continue
            except ValidationError as exc:
                rejected.append(rejected_row(f"line:{line}", field_errors(exc)))
                continue
            items.append(StagedItem(match, RawRecord(payload=row, reference_uri=None, line=line)))
        next_cursor = f"v1:{digest}:{end}" if end < len(rows) else None
        return Page(items=items, rejected=rejected, next_cursor=next_cursor)
