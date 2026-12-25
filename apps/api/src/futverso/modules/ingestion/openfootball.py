"""A provider over openfootball ``football.json`` league files (ADR-029 D3, ADR-031).

One file per season and competition, ``<season>/<code>.json``, read from a commit-pinned
raw URL through ``HttpFetcher`` (one host, one path prefix, one attempt). Each match item
is reduced to an allow-list *before anything else*: ``round``, ``date``, ``time``,
``team1``, ``team2`` and the ``ft``/``ht``/``et``/``p`` score pairs. Every other key
(``goals1``, ``goals2``, ``ground``, anything unknown) is dropped and never stored, logged
or put in an issue. A league file is one stage (``league``); a club plays each other club
once at home, so ``<season ref>:<team1>~<team2>`` identifies a match even if it moves.
Kickoff times are local to the competition's IANA zone (decision N10).
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Self, cast
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from futverso.modules.ingestion.contract import (
    Coverage,
    Feature,
    FieldError,
    InvalidCursorError,
    Page,
    ProviderCompetitionDTO,
    ProviderError,
    ProviderMatchDTO,
    ProviderSchemaError,
    ProviderSeasonDTO,
    RawRecord,
    RejectedRow,
    StagedItem,
)
from futverso.modules.ingestion.http_client import HttpFetcher
from futverso.modules.ingestion.providers import OPENFOOTBALL_SLUG, PIN, REAL_SOURCES
from futverso.modules.ingestion.synthetic_csv import field_errors, rejected_row
from futverso.modules.matches.models import MatchStatus, TimePrecision

MAX_MATCHES = 500
MAX_TEXT_CHARS = 200
STAGE_REF = "league"
SEASON_REF = re.compile(r"(?P<season>\d{4}(?:-\d{2})?)/(?P<code>[a-z]{2,3}\.\d)")
TEXT_KEYS = ("round", "date", "time", "team1", "team2")
SCORE_KEYS = ("ft", "ht", "et", "p")
# The stored raw payload: always exactly these keys (missing values are ``None``).
PAYLOAD_KEYS = (*TEXT_KEYS, *(f"score_{key}" for key in SCORE_KEYS))
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME = re.compile(r"\d{2}:\d{2}")


@dataclass(frozen=True, slots=True)
class Competition:
    name: str
    time_zone: str
    seasons: tuple[str, ...]


# Decision D4 (ADR-029): Série A 2025 only; other leagues are added with their review.
OPENFOOTBALL: dict[str, Competition] = {
    "br.1": Competition("Brasileiro Série A", "America/Sao_Paulo", ("2025",)),
}


class SeasonNotOfferedError(ProviderError):
    code = "SEASON_NOT_OFFERED"


def offered(season_ref: str) -> tuple[str, str, Competition]:
    """``(season, code, competition)`` of a ``<season>/<code>`` reference in the registry;
    raises ``SeasonNotOfferedError`` (before any request) otherwise."""
    match = SEASON_REF.fullmatch(season_ref)
    competition = None if match is None else OPENFOOTBALL.get(match["code"])
    if match is None or competition is None or match["season"] not in competition.seasons:
        raise SeasonNotOfferedError("The season is not offered by this source.")
    return match["season"], match["code"], competition


type Pair = tuple[int, int]


class _ItemError(Exception):
    def __init__(self, loc: str, kind: str) -> None:
        super().__init__(kind)
        self.error = FieldError(loc=loc, type=kind)


def _pair(value: object, loc: str) -> Pair:
    if isinstance(value, list):
        items = cast("list[object]", value)
        if len(items) == 2 and all(type(n) is int and n >= 0 for n in items):
            return cast("int", items[0]), cast("int", items[1])
    raise _ItemError(loc, "score_pair")


def _scores(value: object) -> dict[str, Pair]:
    """A bare ``[h, a]`` is the full-time score; an object keeps ``ft``/``ht``/``et``/``p``
    only. A score without ``ft`` is refused (a match is either unplayed or finished), and
    so is an ``et`` below ``ft``: upstream ``et`` is the score after extra time."""
    if value is None:
        return {}
    if isinstance(value, list):
        return {"ft": _pair(cast("list[object]", value), "score")}
    if not isinstance(value, dict):
        raise _ItemError("score", "score_type")
    data = cast("dict[str, object]", value)
    pairs = {key: _pair(data[key], f"score.{key}") for key in SCORE_KEYS if key in data}
    if pairs and "ft" not in pairs:
        raise _ItemError("score.ft", "missing")
    if "et" in pairs and any(e < f for e, f in zip(pairs["et"], pairs["ft"], strict=True)):
        raise _ItemError("score.et", "score_order")
    return pairs


def _texts(item: dict[str, object]) -> dict[str, str | None]:
    texts: dict[str, str | None] = {}
    for key in TEXT_KEYS:
        value = item.get(key)
        if value is not None and not isinstance(value, str):
            raise _ItemError(key, "string_type")
        if value is not None and len(value) > MAX_TEXT_CHARS:
            raise _ItemError(key, "string_too_long")
        texts[key] = value
    return texts


def _kickoff(texts: dict[str, str | None], zone: ZoneInfo) -> dict[str, object]:
    raw_date, raw_time = texts["date"], texts["time"]
    if raw_date is None:
        if raw_time is not None:
            raise _ItemError("date", "missing")
        return {"time_precision": TimePrecision.UNKNOWN}
    try:
        if _DATE.fullmatch(raw_date) is None:
            raise ValueError
        local = date.fromisoformat(raw_date)
    except ValueError:
        raise _ItemError("date", "date_parsing") from None
    if raw_time is None:
        return {"time_precision": TimePrecision.DATE_ONLY, "local_date": local}
    try:
        if _TIME.fullmatch(raw_time) is None:
            raise ValueError
        clock = time.fromisoformat(raw_time)
    except ValueError:
        raise _ItemError("time", "time_parsing") from None
    scheduled = datetime.combine(local, clock, tzinfo=zone)
    if scheduled.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != scheduled.replace(
        tzinfo=None
    ):  # a local time in a DST gap never happened (an ambiguous one takes its first instant)
        raise _ItemError("time", "time_nonexistent")
    return {"time_precision": TimePrecision.EXACT, "local_date": local, "scheduled_at": scheduled}


def project(item: object) -> tuple[dict[str, str | None], dict[str, Pair]]:
    """The allow-listed texts and score pairs of one item (nothing else is read)."""
    if not isinstance(item, dict):
        raise _ItemError("item", "dict_type")
    data = cast("dict[str, object]", item)
    kept = {key: data[key] for key in (*TEXT_KEYS, "score") if key in data}
    return _texts(kept), _scores(kept.get("score"))


def _payload(texts: dict[str, str | None], scores: dict[str, Pair]) -> dict[str, str | None]:
    payload = dict(texts)
    for key in SCORE_KEYS:
        pair = scores.get(key)
        payload[f"score_{key}"] = None if pair is None else f"{pair[0]}-{pair[1]}"
    return payload


def to_match(
    season_ref: str, code: str, zone: ZoneInfo, texts: dict[str, str | None],
    scores: dict[str, Pair],
) -> ProviderMatchDTO:  # fmt: skip
    for key in ("team1", "team2"):
        if not (texts[key] or "").strip():
            raise _ItemError(key, "missing")
    home, away = (texts["team1"] or "").strip(), (texts["team2"] or "").strip()
    if "et" in scores:  # ADR-008 stores the goals of extra time only
        ft, et = scores["ft"], scores["et"]
        scores = {**scores, "et": (et[0] - ft[0], et[1] - ft[1])}
    score = {
        field: {"home": scores[key][0], "away": scores[key][1]}
        for field, key in (("regular", "ft"), ("extra_time", "et"), ("penalties", "p"))
        if key in scores
    }
    return ProviderMatchDTO.model_validate(
        {
            "external_id": f"{season_ref}:{home}~{away}",
            "competition_ref": code,
            "season_ref": season_ref,
            "stage_ref": STAGE_REF,
            "round_ref": (texts["round"] or "").strip() or None,
            "home_ref": home,
            "away_ref": away,
            "status": MatchStatus.FINISHED if "ft" in scores else MatchStatus.SCHEDULED,
            **_kickoff(texts, zone),
            **score,
        }
    )


class OpenfootballProvider:
    """``FootballProvider`` over ``football.json`` at commit ``pin``; ``async with``
    closes its fetcher. Competitions and seasons come from the registry: no request."""

    def __init__(self, fetcher: HttpFetcher, *, pin: str) -> None:
        if PIN.fullmatch(pin) is None:
            raise ValueError("invalid pin")
        target = REAL_SOURCES[OPENFOOTBALL_SLUG]
        self._fetcher = fetcher
        self._base = f"https://{target.host}{target.prefix}{pin}/"

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._fetcher.aclose()

    @property
    def source_slug(self) -> str:
        return OPENFOOTBALL_SLUG

    @property
    def synthetic(self) -> bool:
        return False

    @property
    def requests_sent(self) -> int:
        return self._fetcher.requests_sent

    def capabilities(self) -> Coverage:
        return Coverage(
            features=frozenset({Feature.FIXTURES, Feature.SCORES}),
            supports_updated_since=False,
            max_page_size=MAX_MATCHES,
        )

    async def list_competitions(self) -> list[ProviderCompetitionDTO]:
        return [
            ProviderCompetitionDTO(external_id=code, name=competition.name)
            for code, competition in OPENFOOTBALL.items()
        ]

    async def list_seasons(self, competition_ref: str) -> list[ProviderSeasonDTO]:
        competition = OPENFOOTBALL.get(competition_ref)
        if competition is None:
            raise SeasonNotOfferedError("The competition is not offered by this source.")
        return [
            ProviderSeasonDTO(
                external_id=f"{season}/{competition_ref}",
                competition_ref=competition_ref,
                label=season,
            )
            for season in competition.seasons
        ]

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        """The whole file as one page (one request). Bad items become rejected rows with
        locations and types only."""
        del updated_since
        if cursor is not None:
            raise InvalidCursorError("This source has no pages.")
        season, code, competition = offered(season_ref)
        path = f"{season}/{code}.json"
        body = await self._fetcher.get_json(path)
        matches = body.get("matches")
        if not isinstance(matches, list) or len(cast("list[object]", matches)) > MAX_MATCHES:
            raise ProviderSchemaError("The response does not have the expected shape.")
        zone = ZoneInfo(competition.time_zone)
        items: list[StagedItem] = []
        rejected: list[RejectedRow] = []
        for index, item in enumerate(cast("list[object]", matches)):
            record_ref = f"item:{index}"
            try:
                texts, scores = project(item)
                match = to_match(season_ref, code, zone, texts, scores)
            except _ItemError as exc:
                rejected.append(rejected_row(record_ref, [exc.error]))
                continue
            except ValidationError as exc:
                rejected.append(rejected_row(record_ref, field_errors(exc)))
                continue
            raw = RawRecord(
                payload=_payload(texts, scores), reference_uri=self._base + path, line=index + 1
            )
            items.append(StagedItem(match, raw))
        return Page(items=items, rejected=rejected)
