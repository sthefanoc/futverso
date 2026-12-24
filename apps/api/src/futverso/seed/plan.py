"""The demo dataset as pure data: clubs, venues, fixtures and results. No database.

Everything is fictional and deterministic: invented place names, the user-assigned
country code ``ZZ``, ``.example`` URLs (RFC 2606) and results drawn from
``random.Random`` seeded with the edition and slot (stable across platforms). Running the
plan twice yields the same data.

The ordering used to pick who stays for 2032 and who plays the 2032 playoff is a seed-only
approximation (points, goal difference, goals for, slug). It is not the ruleset's
tie-breakers: standings arrive in Stage 04.
"""

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta

COUNTRY = "ZZ"
COMPETITION_SLUG = "liga-ficticia-demo"
COMPETITION_NAME = "Liga Fictícia (demo)"
SOURCE_SLUG = "futverso-demo"
SOURCE_HOMEPAGE = "https://demo.futverso.example/"
SOURCE_TERMS = "https://demo.futverso.example/terms"
LEAGUE_STAGE = "pontos-corridos"
PLAYOFF_STAGE = "playoff"


@dataclass(frozen=True, slots=True)
class ClubSpec:
    slug: str
    name: str
    town: str
    state_code: str
    aliases: tuple[str, ...] = ()

    @property
    def venue_slug(self) -> str:
        return f"estadio-{self.slug}"

    @property
    def venue_name(self) -> str:
        return f"Estádio de {self.town}"


def _club(slug: str, name: str, town: str, state: str, *aliases: str) -> ClubSpec:
    return ClubSpec(slug, name, town, state, aliases)


# Invented place names. Two clubs share a canonical name in different states (homonyms
# are distinct clubs, ADR-006).
CLUBS: tuple[ClubSpec, ...] = (
    _club("atletico-vartella", "Atlético Vartella", "Vartella", "AA", "Vartella"),
    _club("morunga-fc", "Morunga Futebol Clube", "Morunga", "AA", "Morunga"),
    _club("sport-belquira", "Sport Belquira", "Belquira", "BB"),
    _club("sorvante-ec", "Sorvante Esporte Clube", "Sorvante", "BB"),
    _club("pimarel-atletico", "Pimarel Atlético", "Pimarel", "CC"),
    _club("ondaval-fc", "Ondaval FC", "Ondaval", "CC"),
    _club("tavorim-sc", "Tavorim Sport Club", "Tavorim", "DD"),
    _club("ec-lumiara-aa", "Esporte Clube Lumiara", "Lumiara", "AA", "Lumiara do Norte"),
    _club("ec-lumiara-bb", "Esporte Clube Lumiara", "Lumiara", "BB", "Lumiara do Sul"),
    _club("crestolo-fc", "Crestolo FC", "Crestolo", "DD"),
    _club("faralha-atletico", "Faralha Atlético", "Faralha", "AA"),
    _club("grimanto-ec", "Grimanto Esporte Clube", "Grimanto", "BB"),
    _club("jundavel-fc", "Jundavel FC", "Jundavel", "CC"),
    _club("quessara-sc", "Quessara Sport Club", "Quessara", "DD"),
    _club("ribalto-atletico", "Ribalto Atlético", "Ribalto", "AA"),
    _club("solvanha-fc", "Solvanha FC", "Solvanha", "BB"),
    _club("tervalia-ec", "Tervália Esporte Clube", "Tervália", "CC"),
    _club("ulmarim-fc", "Ulmarim FC", "Ulmarim", "DD"),
    _club("vescada-sc", "Vescada Sport Club", "Vescada", "AA"),
    _club("zimbral-atletico", "Zimbral Atlético", "Zimbral", "BB"),
    # Newcomers of the 24-club 2032 edition.
    _club("alcarvo-fc", "Alcarvo FC", "Alcarvo", "CC"),
    _club("borunda-ec", "Borunda Esporte Clube", "Borunda", "DD"),
    _club("calvessa-sc", "Calvessa Sport Club", "Calvessa", "AA"),
    _club("dorimar-atletico", "Dorimar Atlético", "Dorimar", "BB"),
    _club("esmerito-fc", "Esmerito FC", "Esmerito", "CC"),
    _club("fontanor-ec", "Fontanor Esporte Clube", "Fontanor", "DD"),
    _club("galvira-sc", "Galvira Sport Club", "Galvira", "AA"),
    _club("harmenda-fc", "Harmenda FC", "Harmenda", "BB"),
)
FIRST_EDITION_CLUBS = 20
STAYING_CLUBS = 16  # the bottom four of 2031 are relegated (outcome slot 17-20)


@dataclass(frozen=True, slots=True)
class Kickoff:
    """``at`` is None for a date-only fixture."""

    on: date
    at: datetime | None


@dataclass(frozen=True, slots=True)
class Result:
    home: int
    away: int
    awarded: bool = False
    extra_time: tuple[int, int] | None = None
    penalties: tuple[int, int] | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Fixture:
    slot: str
    round: int
    home: str  # club slug
    away: str
    kickoff: Kickoff
    leg: int | None = None


@dataclass(frozen=True, slots=True)
class Edition:
    label: str
    ruleset_version: str
    start: date
    clubs: tuple[str, ...]
    fixtures: tuple[Fixture, ...]
    rounds: int
    results: dict[str, Result] = field(default_factory=dict[str, Result])  # as first published

    @property
    def end(self) -> date:
        if not self.fixtures:  # structure only: the last round's week
            return self.start + timedelta(weeks=self.rounds - 1)
        return max(fixture.kickoff.on for fixture in self.fixtures)


def kickoff(on: date, hour: int | None) -> Kickoff:
    return Kickoff(on, None if hour is None else datetime.combine(on, time(hour), tzinfo=UTC))


def observed_after(value: Kickoff) -> datetime:
    """When a result was observed: two hours after kickoff (date-only: 22:00 UTC)."""
    base = value.at or datetime.combine(value.on, time(20), tzinfo=UTC)
    return base + timedelta(hours=2)


def double_round_robin(clubs: Sequence[str], start: date) -> tuple[Fixture, ...]:
    """Circle method: ``2 (n - 1)`` weekly rounds of ``n / 2`` matches, home and away.

    Every fifth round's last match is date-only (no kickoff time published).
    """
    n = len(clubs)
    if n % 2:
        msg = "a round robin needs an even number of clubs"
        raise ValueError(msg)
    order = list(clubs)
    first_half: list[list[tuple[str, str]]] = []
    for number in range(n - 1):
        pairs = [(order[i], order[n - 1 - i]) for i in range(n // 2)]
        if number % 2:
            pairs[0] = (pairs[0][1], pairs[0][0])
        first_half.append(pairs)
        order = [order[0], order[-1], *order[1:-1]]
    second_half = [[(away, home) for home, away in pairs] for pairs in first_half]
    fixtures: list[Fixture] = []
    for number, pairs in enumerate([*first_half, *second_half], start=1):
        on = start + timedelta(weeks=number - 1)
        for index, (home, away) in enumerate(pairs, start=1):
            date_only = number % 5 == 0 and index == len(pairs)
            hour = None if date_only else (19 if index % 2 else 22)
            fixtures.append(
                Fixture(f"r{number:02d}-m{index:02d}", number, home, away, kickoff(on, hour))
            )
    return tuple(fixtures)


_HOME_GOALS = (22, 33, 25, 12, 6, 2)
_AWAY_GOALS = (32, 35, 20, 9, 3, 1)


def draw_result(label: str, slot: str) -> Result:
    rng = random.Random(f"{label}/{slot}")  # noqa: S311 - demo data, not security
    goals = range(6)
    return Result(rng.choices(goals, _HOME_GOALS)[0], rng.choices(goals, _AWAY_GOALS)[0])


def ranking(
    fixtures: Iterable[Fixture],
    results: dict[str, Result],
    adjustments: dict[str, int] | None = None,
) -> list[str]:
    """Club slugs by points, goal difference, goals for, then slug (seed-only ordering)."""
    points: dict[str, int] = {}
    difference: dict[str, int] = {}
    scored: dict[str, int] = {}
    for fixture in fixtures:
        result = results.get(fixture.slot)
        for club in (fixture.home, fixture.away):
            points.setdefault(club, 0)
            difference.setdefault(club, 0)
            scored.setdefault(club, 0)
        if result is None:
            continue
        for club, own, other in (
            (fixture.home, result.home, result.away),
            (fixture.away, result.away, result.home),
        ):
            points[club] += 3 if own > other else 1 if own == other else 0
            difference[club] += own - other
            scored[club] += own
    for club, delta in (adjustments or {}).items():
        points[club] += delta
    return sorted(points, key=lambda club: (-points[club], -difference[club], -scored[club], club))


# The scripted events of the demo (each one exercises a part of the model).
POSTPONED_2031 = "r30-m01"  # postponed, rescheduled, then played
RESCHEDULED_2031_ON = date(2031, 12, 24)
CORRECTED_2031 = "r10-m03"  # a published score corrected later
SANCTION_2031 = ("2031-sanction-1", "tavorim-sc", -3, -6)  # applied, then amended
AWARDED_2032 = "r40-m02"  # awarded 3-0 by the fictional tribunal
SANCTION_2032 = ("2032-sanction-1", "alcarvo-fc", -4)  # applied, then revoked on appeal


def corrected(result: Result) -> Result:
    return replace(result, home=result.home + 1, note="Score corrected after video review.")


# The 2033 edition has a structure but no fixtures: a source feed fills it through
# ingestion (task 03.4b, ``seed/ingestion/futverso-demo-feed-2033.csv``). It reuses the
# 20-club 2031 ruleset and the first twenty clubs, whose source references are
# ``club-001`` to ``club-020``.
THIRD_LABEL = "2033"
THIRD_RULESET = "2031"


@dataclass(frozen=True, slots=True)
class DemoPlan:
    first: Edition
    second: Edition
    playoff: tuple[Fixture, ...]
    playoff_results: dict[str, Result]
    third: Edition


def build_plan() -> DemoPlan:
    first_clubs = tuple(club.slug for club in CLUBS[:FIRST_EDITION_CLUBS])
    first_fixtures = double_round_robin(first_clubs, date(2031, 4, 6))
    first_results = {f.slot: draw_result("2031", f.slot) for f in first_fixtures}
    final_results = {**first_results, CORRECTED_2031: corrected(first_results[CORRECTED_2031])}
    first = Edition("2031", "2031", date(2031, 4, 6), first_clubs, first_fixtures, 38,
                    first_results)  # fmt: skip
    _, club, _, amended = SANCTION_2031
    table = ranking(first_fixtures, final_results, {club: amended})
    second_clubs = (
        *table[:STAYING_CLUBS],
        *(spec.slug for spec in CLUBS[FIRST_EDITION_CLUBS:]),
    )
    second_fixtures = double_round_robin(second_clubs, date(2032, 2, 1))
    second_results = {f.slot: draw_result("2032", f.slot) for f in second_fixtures}
    second_results[AWARDED_2032] = Result(
        3, 0, awarded=True, note="Awarded 3-0 by the fictional league tribunal."
    )
    second = Edition("2032", "2032", date(2032, 2, 1), second_clubs, second_fixtures, 46,
                     second_results)  # fmt: skip
    # The sanction is revoked, so the final table counts no adjustment.
    third, fourth = ranking(second_fixtures, second_results)[2:4]
    last = second.end
    playoff = (
        Fixture("ida", 1, fourth, third, kickoff(last + timedelta(days=7), 22), leg=1),
        Fixture("volta", 2, third, fourth, kickoff(last + timedelta(days=14), 22), leg=2),
    )
    playoff_results = {
        "ida": Result(1, 0),
        "volta": Result(1, 0, extra_time=(0, 0), penalties=(4, 3)),  # 1-1 on aggregate
    }
    third = Edition(THIRD_LABEL, THIRD_RULESET, date(2033, 4, 3),
                    tuple(club.slug for club in CLUBS[:FIRST_EDITION_CLUBS]), (), 38)  # fmt: skip
    return DemoPlan(first, second, playoff, playoff_results, third)
