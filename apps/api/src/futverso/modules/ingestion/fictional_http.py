"""A provider over the fictional JSON feed (``futverso.seed.fictional_feed``, ADR-028).

Each match item is an object keyed exactly by the CSV ``HEADER`` and goes through the CSV
provider's own row helpers, so both providers produce the same DTO (and checksum) for the
same row: a CSV sync followed by an HTTP sync stages nothing new. Every request goes
through ``HttpFetcher`` (allow-list, retries, limits). Synthetic sources only.
"""

import re
from datetime import datetime
from typing import Self, cast
from urllib.parse import quote

from pydantic import BaseModel, ValidationError

from futverso.modules.ingestion.contract import (
    Coverage,
    Feature,
    FieldError,
    InvalidCursorError,
    Page,
    ProviderCompetitionDTO,
    ProviderSchemaError,
    ProviderSeasonDTO,
    RawRecord,
    RejectedRow,
    StagedItem,
)
from futverso.modules.ingestion.http_client import HttpFetcher
from futverso.modules.ingestion.synthetic_csv import (
    HEADER,
    MAX_CELL_CHARS,
    MAX_PAGE_SIZE,
    RowError,
    field_errors,
    rejected_row,
    row_to_match,
)

_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
CURSOR = re.compile(r"v1:(0|[1-9][0-9]{0,6})")
_KEYS = frozenset(HEADER)


def _segment(ref: str) -> str:
    return quote(ref, safe="")


def _object(value: object) -> dict[str, object] | None:
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def _items(body: dict[str, object], limit: int = MAX_PAGE_SIZE) -> list[object]:
    items = body.get("items")
    if not isinstance(items, list) or len(cast("list[object]", items)) > limit:
        raise ProviderSchemaError("The response does not have the expected shape.")
    return cast("list[object]", items)


def _dto[T: BaseModel](model: type[T], item: object, keys: dict[str, str], **fixed: str) -> T:
    """``model`` from ``item`` (``keys``: DTO field -> JSON key) and ``fixed`` values; any
    mismatch is a schema error with a fixed text (Pydantic messages can echo the value)."""
    data = _object(item)
    if data is None:
        raise ProviderSchemaError("The response does not have the expected shape.")
    try:
        return model.model_validate({**{n: data.get(k) for n, k in keys.items()}, **fixed})
    except ValidationError:
        raise ProviderSchemaError("The response does not have the expected shape.") from None


def _row(item: object) -> dict[str, str | None] | list[FieldError]:
    """The item as a CSV row (``""`` read as missing, like the CSV), or its field errors:
    locations and types only, never a value or an unexpected key."""
    data = _object(item)
    if data is None:
        return [FieldError(loc="item", type="dict_type")]
    errors = [FieldError(loc=key, type="missing") for key in HEADER if key not in data]
    if not data.keys() <= _KEYS:
        errors.append(FieldError(loc="item", type="extra_forbidden"))
    row: dict[str, str | None] = {}
    for key in HEADER:
        value = data.get(key)
        if not (value is None or isinstance(value, str)):
            errors.append(FieldError(loc=key, type="string_type"))
        elif value is not None and len(value) > MAX_CELL_CHARS:
            errors.append(FieldError(loc=key, type="string_too_long"))
        else:
            row[key] = value or None
    return errors or row


class FictionalHttpProvider:
    """``FootballProvider`` over the fictional HTTP feed; ``async with`` closes it."""

    def __init__(self, fetcher: HttpFetcher, *, source_slug: str, page_size: int = 200) -> None:
        if _SLUG.fullmatch(source_slug) is None:
            raise ValueError("invalid source slug")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("invalid page size")
        self._fetcher = fetcher
        self._slug = source_slug
        self._page_size = page_size

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._fetcher.aclose()

    @property
    def source_slug(self) -> str:
        return self._slug

    @property
    def synthetic(self) -> bool:
        return True

    @property
    def requests_sent(self) -> int:
        return self._fetcher.requests_sent

    def capabilities(self) -> Coverage:
        return Coverage(
            features=frozenset({Feature.FIXTURES, Feature.SCORES}),
            supports_updated_since=False,
            max_page_size=MAX_PAGE_SIZE,
        )

    async def list_competitions(self) -> list[ProviderCompetitionDTO]:
        body = await self._fetcher.get_json("competitions")
        return [
            _dto(ProviderCompetitionDTO, item, {"external_id": "id", "name": "name"})
            for item in _items(body)
        ]

    async def list_seasons(self, competition_ref: str) -> list[ProviderSeasonDTO]:
        body = await self._fetcher.get_json(f"competitions/{_segment(competition_ref)}/seasons")
        keys = {"external_id": "id", "label": "label"}
        return [
            _dto(ProviderSeasonDTO, item, keys, competition_ref=competition_ref)
            for item in _items(body)
        ]

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        """One feed page from ``cursor``. ``updated_since`` is ignored (a full resync; the
        run service skips unchanged records). Bad items become rejected rows."""
        del updated_since
        if cursor is not None and CURSOR.fullmatch(cursor) is None:
            raise InvalidCursorError("The cursor was not issued by this feed.")
        params: dict[str, str | int] = {"page_size": self._page_size}
        if cursor is not None:
            params["cursor"] = cursor
        body = await self._fetcher.get_json(f"seasons/{_segment(season_ref)}/matches", params)
        next_cursor = body.get("next_cursor")
        if next_cursor is not None and (
            not isinstance(next_cursor, str) or CURSOR.fullmatch(next_cursor) is None
        ):
            raise ProviderSchemaError("The response does not have the expected shape.")
        items: list[StagedItem] = []
        rejected: list[RejectedRow] = []
        for index, item in enumerate(_items(body, self._page_size)):
            record_ref = f"item:{cursor or 'v1:0'}:{index}"
            row = _row(item)
            if isinstance(row, list):
                rejected.append(rejected_row(record_ref, row))
                continue
            if row["season_ref"] != season_ref:
                rejected.append(rejected_row(record_ref, [FieldError("season_ref", "mismatch")]))
                continue
            try:
                match = row_to_match(row)
            except RowError as exc:
                rejected.append(rejected_row(record_ref, [exc.error]))
                continue
            except ValidationError as exc:
                rejected.append(rejected_row(record_ref, field_errors(exc)))
                continue
            items.append(
                StagedItem(match, RawRecord(payload=row, reference_uri=None, line=index + 1))
            )
        return Page(items=items, rejected=rejected, next_cursor=next_cursor)
