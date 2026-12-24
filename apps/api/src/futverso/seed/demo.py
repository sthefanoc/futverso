"""Loads the demo plan through the domain services (task 02.5a, ADR-021).

The 2033 edition is created as a structure only (clubs, stage, rounds, no fixtures) for
the ingestion demo (task 03.4b): it adds no release.

Deterministic and idempotent: catalog rows are found by their natural keys before they
are created, and each dataset release carries its step name in its note (the ledger), so
a second run publishes nothing. A session-level advisory lock serializes concurrent
runs. Refused outside the ``local`` and ``test`` environments, and refused when the demo
source exists but is not an approved synthetic source.
"""

import contextlib
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli.rules_file import RulesFile, load_rules_file
from futverso.modules.catalog import public as catalog
from futverso.modules.catalog import service as catalog_service
from futverso.modules.catalog.models import CompetitionCategory, SeasonStatus, StageType
from futverso.modules.catalog.normalization import normalize_name
from futverso.modules.matches import public as matches
from futverso.modules.matches.models import MatchStatus, ReleaseCause, TimePrecision
from futverso.modules.matches.rules import MatchState, Score
from futverso.modules.matches.service import (
    AdjustmentAmendment,
    AdjustmentChange,
    AdjustmentRevocation,
    MatchUpdate,
    NewAdjustment,
    NewMatch,
    publish_release,
)
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.errors import MappingConflictError
from futverso.modules.provenance.models import LicenceStatus, MappingEntity, SourceKind
from futverso.modules.provenance.service import SourceUses
from futverso.seed.plan import (
    CLUBS,
    COMPETITION_NAME,
    COMPETITION_SLUG,
    CORRECTED_2031,
    COUNTRY,
    LEAGUE_STAGE,
    PLAYOFF_STAGE,
    POSTPONED_2031,
    RESCHEDULED_2031_ON,
    SANCTION_2031,
    SANCTION_2032,
    SOURCE_HOMEPAGE,
    SOURCE_SLUG,
    SOURCE_TERMS,
    DemoPlan,
    Edition,
    Fixture,
    Kickoff,
    Result,
    build_plan,
    corrected,
    kickoff,
    observed_after,
)

ALLOWED_ENVIRONMENTS = frozenset({"local", "test"})
DEFAULT_ACTOR = "seed:demo"
STEP_PREFIX = "seed-demo: "
RULESET_DIR = Path(__file__).resolve().parent / "rulesets"
RULESET_FILES = (
    "liga-ficticia-demo-2031.json",
    "liga-ficticia-demo-2032.json",
    "liga-ficticia-demo-2032-playoff.json",
)
PLAYOFF_RULESET = "2032-playoff"
STEPS = (
    "2031-fixtures",
    "2031-results-1",
    "2031-results-2",
    "2031-rescheduled",
    "2031-rescheduled-played",
    "2031-correction",
    "2032-fixtures",
    "2032-results-1",
    "2032-results-2",
    "2032-sanction-revoked",
    "2032-playoff-fixtures",
    "2032-playoff-results",
)
_LOCK = "hashtextextended('futverso.seed-demo', 0)"


class SeedRefusedError(Exception):
    """The seed may not run here (environment or source); nothing was written."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True, slots=True)
class PublishedStep:
    step: str
    version: int
    match_revisions: int
    point_adjustments: int


@dataclass(slots=True)
class SeedReport:
    created: Counter[str] = field(default_factory=Counter[str])
    published: list[PublishedStep] = field(default_factory=list[PublishedStep])
    skipped_steps: list[str] = field(default_factory=list[str])

    def as_dict(self) -> dict[str, object]:
        return {
            "created": dict(sorted(self.created.items())),
            "releases": [
                {
                    "step": item.step,
                    "version": item.version,
                    "match_revisions": item.match_revisions,
                    "point_adjustments": item.point_adjustments,
                }
                for item in self.published
            ],
            "skipped_steps": self.skipped_steps,
        }


def load_rulesets() -> list[RulesFile]:
    return [load_rules_file(RULESET_DIR / name) for name in RULESET_FILES]


async def seed_demo(
    session: AsyncSession, *, app_env: str, actor: str = DEFAULT_ACTOR
) -> SeedReport:
    """Load the demo dataset (or the missing part of it) and return what was written."""
    if app_env not in ALLOWED_ENVIRONMENTS:
        raise SeedRefusedError("The demo seed runs only in the local and test environments.")
    rulesets = load_rulesets()  # before the lock: a broken package file writes nothing
    await session.execute(text(f"SELECT pg_advisory_lock({_LOCK})"))
    try:
        seeder = _Seeder(session, actor, build_plan())
        await seeder.run(rulesets)
        return seeder.report
    finally:
        with contextlib.suppress(SQLAlchemyError):  # the lock also ends with the connection
            await session.execute(text(f"SELECT pg_advisory_unlock({_LOCK})"))
            await session.commit()


def _state(fixture: Fixture, venue_id: uuid.UUID, **changes: object) -> MatchState:
    state = MatchState(
        status=MatchStatus.SCHEDULED,
        time_precision=TimePrecision.EXACT if fixture.kickoff.at else TimePrecision.DATE_ONLY,
        scheduled_at=fixture.kickoff.at,
        local_date=fixture.kickoff.on,
        venue_id=venue_id,
    )
    return replace(state, **changes)  # pyright: ignore[reportArgumentType]


def _result_changes(result: Result) -> dict[str, object]:
    return {
        "status": MatchStatus.AWARDED if result.awarded else MatchStatus.FINISHED,
        "regular": Score(result.home, result.away),
        "extra_time": None if result.extra_time is None else Score(*result.extra_time),
        "penalties": None if result.penalties is None else Score(*result.penalties),
        "counted": True,
        "note": result.note,
    }


def _rescheduled() -> Kickoff:
    return kickoff(RESCHEDULED_2031_ON, 22)


@dataclass(slots=True)
class _Season:
    season_id: uuid.UUID
    stage_ids: dict[str, uuid.UUID]
    participations: dict[str, uuid.UUID]  # club slug -> participation id
    rounds: dict[str, dict[int, uuid.UUID]]  # stage slug -> sequence -> round id


type _Built = tuple[list[NewMatch | MatchUpdate], list[AdjustmentChange]]
type _Changes = Callable[[uuid.UUID], Awaitable[_Built]]


class _Seeder:
    def __init__(self, session: AsyncSession, actor: str, plan: DemoPlan) -> None:
        self.session = session
        self.actor = actor
        self.plan = plan
        self.report = SeedReport()
        self.source_id = uuid.UUID(int=0)
        self.clubs: dict[str, uuid.UUID] = {}
        self.venues: dict[str, uuid.UUID] = {}
        self.done: dict[str, int] = {}

    async def run(self, rulesets: Sequence[RulesFile]) -> None:
        self.source_id = await self._source()
        competition_id = await self._competition()
        ruleset_ids = {item.version: await self._ruleset(competition_id, item) for item in rulesets}
        await self._clubs_and_venues()
        first = await self._season(competition_id, self.plan.first, ruleset_ids)
        second = await self._season(
            competition_id,
            self.plan.second,
            ruleset_ids,
            playoff_ruleset=ruleset_ids[PLAYOFF_RULESET],
        )
        await self._season(competition_id, self.plan.third, ruleset_ids)
        self.done = await matches.release_versions_by_note(
            self.session, [STEP_PREFIX + step for step in STEPS]
        )
        await self._first_edition(first)
        await self._second_edition(second)

    # Catalog and provenance (found by natural key, else created).

    async def _source(self) -> uuid.UUID:
        found = await provenance.source_by_slug(self.session, SOURCE_SLUG)
        if found is not None:
            if not found.is_synthetic or found.licence_status != LicenceStatus.APPROVED:
                raise SeedRefusedError(
                    "The demo source exists but is not an approved synthetic source."
                )
            return found.id
        source = await provenance_service.register_source(
            self.session,
            slug=SOURCE_SLUG,
            name="Futverso demo data (fictional)",
            kind=SourceKind.MANUAL,
            homepage_url=SOURCE_HOMEPAGE,
            terms_url=SOURCE_TERMS,
            attribution="Fictional data generated by the Futverso demo seed.",
            is_synthetic=True,
            synthetic_uses=SourceUses(
                storage=True, display=True, redistribution=True, derived=True, ml=True, fantasy=True
            ),
        )
        self.report.created["sources"] += 1
        return source.id

    async def _competition(self) -> uuid.UUID:
        found = await catalog.competition_id_by_slug(self.session, COMPETITION_SLUG)
        if found is not None:
            return found
        competition = await catalog_service.create_competition(
            self.session,
            slug=COMPETITION_SLUG,
            name=COMPETITION_NAME,
            country_code=COUNTRY,
            category=CompetitionCategory.LEAGUE,
            level=1,
        )
        self.report.created["competitions"] += 1
        return competition.id

    async def _ruleset(self, competition_id: uuid.UUID, item: RulesFile) -> uuid.UUID:
        if item.competition != COMPETITION_SLUG:
            raise SeedRefusedError("A packaged ruleset names another competition.")
        if await catalog.ruleset_id_by_version(self.session, competition_id, item.version) is None:
            self.report.created["rulesets"] += 1
        ruleset = await catalog_service.register_ruleset(  # idempotent on identical content
            self.session,
            competition_id=competition_id,
            version=item.version,
            config=item.raw_config,
            regulation_uri=item.regulation_uri,
            effective_from=item.effective_from,
        )
        return ruleset.id

    async def _clubs_and_venues(self) -> None:
        session = self.session
        self.clubs = await catalog.club_ids_by_slug(session, [club.slug for club in CLUBS])
        self.venues = await catalog.venue_ids_by_slug(session, [club.venue_slug for club in CLUBS])
        for index, spec in enumerate(CLUBS, start=1):
            if spec.slug not in self.clubs:
                club = await catalog_service.create_club(
                    session,
                    slug=spec.slug,
                    canonical_name=spec.name,
                    country_code=COUNTRY,
                    state_code=spec.state_code,
                )
                self.clubs[spec.slug] = club.id
                self.report.created["clubs"] += 1
            club_id = self.clubs[spec.slug]
            known = await catalog.club_alias_names(session, club_id)
            for alias in spec.aliases:
                if normalize_name(alias) not in known:
                    await catalog_service.add_club_alias(
                        session, club_id=club_id, name=alias, source_id=self.source_id
                    )
                    self.report.created["club_aliases"] += 1
            if spec.venue_slug not in self.venues:
                venue = await catalog_service.create_venue(
                    session,
                    slug=spec.venue_slug,
                    name=spec.venue_name,
                    country_code=COUNTRY,
                    city=spec.town,
                    state_code=spec.state_code,
                )
                self.venues[spec.venue_slug] = venue.id
                self.report.created["venues"] += 1
            await self._mapping(f"club-{index:03d}", club_id)

    async def _mapping(self, external_id: str, club_id: uuid.UUID) -> None:
        resolved = await provenance_service.resolve_mapping(
            self.session,
            source_id=self.source_id,
            entity_type=MappingEntity.CLUB,
            external_id=external_id,
        )
        if resolved is not None:
            return
        try:
            mapping = await provenance_service.propose_mapping(
                self.session,
                source_id=self.source_id,
                entity_type=MappingEntity.CLUB,
                external_id=external_id,
                canonical_id=club_id,
                proposed_by=self.actor,
            )
        except MappingConflictError:
            return  # proposed by an interrupted run and left for review
        await provenance_service.confirm_mapping(
            self.session, mapping_id=mapping.id, reviewed_by=self.actor
        )
        self.report.created["external_mappings"] += 1

    async def _season(
        self,
        competition_id: uuid.UUID,
        edition: Edition,
        ruleset_ids: dict[str, uuid.UUID],
        *,
        playoff_ruleset: uuid.UUID | None = None,
    ) -> _Season:
        session = self.session
        season_id = await catalog.season_id_by_label(session, competition_id, edition.label)
        # The season ends with its last match: the playoff (2032) or a match rescheduled
        # after the last round (2031). A season without fixtures (2033) ends with its last
        # round and has not started.
        if playoff_ruleset:
            end = edition.end + timedelta(days=14)
        elif edition.fixtures:
            end = max(edition.end, RESCHEDULED_2031_ON)
        else:
            end = edition.end
        if season_id is None:
            season = await catalog_service.create_season(
                session,
                competition_id=competition_id,
                label=edition.label,
                ruleset_id=ruleset_ids[edition.ruleset_version],
                status=SeasonStatus.COMPLETED if edition.fixtures else SeasonStatus.SCHEDULED,
                start_date=edition.start,
                end_date=end,
            )
            season_id = season.id
            self.report.created["seasons"] += 1
        participations = await catalog.participation_ids_by_club(session, season_id)
        by_slug: dict[str, uuid.UUID] = {}
        for slug in edition.clubs:
            club_id = self.clubs[slug]
            if club_id not in participations:
                row = await catalog_service.create_participation(
                    session, season_id=season_id, club_id=club_id
                )
                participations[club_id] = row.id
                self.report.created["participations"] += 1
            by_slug[slug] = participations[club_id]
        stages = await catalog.stage_ids_by_slug(session, season_id)
        wanted: list[tuple[str, str, StageType, uuid.UUID | None]] = [
            (LEAGUE_STAGE, "Pontos corridos", StageType.LEAGUE, None)
        ]
        if playoff_ruleset is not None:
            wanted.append(
                (PLAYOFF_STAGE, "Playoff continental", StageType.PLAYOFF, playoff_ruleset)
            )
        for sequence, (slug, name, stage_type, override) in enumerate(wanted, start=1):
            if slug not in stages:
                stage = await catalog_service.create_stage(
                    session, season_id=season_id, slug=slug, name=name, type=stage_type,
                    sequence=sequence, ruleset_id=override,
                )  # fmt: skip
                stages[slug] = stage.id
                self.report.created["stages"] += 1
        season = _Season(season_id, stages, by_slug, {})
        league_rounds = [
            (number, f"Rodada {number}", edition.start + timedelta(weeks=number - 1))
            for number in range(1, edition.rounds + 1)
        ]
        await self._members(stages[LEAGUE_STAGE], list(by_slug.values()))
        season.rounds[LEAGUE_STAGE] = await self._rounds(stages[LEAGUE_STAGE], league_rounds)
        if playoff_ruleset is not None:
            playoff = self.plan.playoff
            await self._members(
                stages[PLAYOFF_STAGE], [by_slug[playoff[0].home], by_slug[playoff[0].away]]
            )
            season.rounds[PLAYOFF_STAGE] = await self._rounds(
                stages[PLAYOFF_STAGE],
                [(1, "Ida", playoff[0].kickoff.on), (2, "Volta", playoff[1].kickoff.on)],
            )
        return season

    async def _members(self, stage_id: uuid.UUID, participation_ids: Sequence[uuid.UUID]) -> None:
        members = await catalog.stage_member_ids(self.session, stage_id)
        for participation_id in participation_ids:
            if participation_id not in members:
                await catalog_service.add_stage_member(
                    self.session, stage_id=stage_id, participation_id=participation_id
                )
                self.report.created["stage_memberships"] += 1

    async def _rounds(
        self, stage_id: uuid.UUID, rounds: Sequence[tuple[int, str, date]]
    ) -> dict[int, uuid.UUID]:
        found = await catalog.round_ids_by_sequence(self.session, stage_id)
        for number, label, on in rounds:
            if number not in found:
                row = await catalog_service.create_round(
                    self.session, stage_id=stage_id, sequence=number, label=label,
                    number=number, start_date=on, end_date=on,
                )  # fmt: skip
                found[number] = row.id
                self.report.created["rounds"] += 1
        return found

    # Dataset releases (the ledger: one note per step).

    async def _step(
        self, step: str, build: _Changes, *, cause: ReleaseCause = ReleaseCause.SEED
    ) -> None:
        note = STEP_PREFIX + step
        if note in self.done:
            self.report.skipped_steps.append(step)
            return
        record = await provenance_service.record_observation(
            self.session,
            source_id=self.source_id,
            record_type="demo_release",
            external_id=step,
            acquired_at=datetime.now(UTC),
            payload={"schema_version": 1, "step": step},
        )
        changes, adjustments = await build(record.id)
        result = await publish_release(
            self.session, cause=cause, created_by=self.actor, changes=changes,
            adjustments=adjustments, note=note,
        )  # fmt: skip
        if result.release is not None:
            self.done[note] = result.release.version
            self.report.published.append(
                PublishedStep(
                    step,
                    result.release.version,
                    result.revisions_written,
                    len(result.adjustment_ids),
                )
            )

    def _venue(self, club_slug: str) -> uuid.UUID:
        return self.venues[f"estadio-{club_slug}"]

    def _fixtures(
        self, season: _Season, stage: str, fixtures: Sequence[Fixture], record_id: uuid.UUID
    ) -> list[NewMatch | MatchUpdate]:
        observed = datetime.combine(
            fixtures[0].kickoff.on - timedelta(days=30), time(12), tzinfo=UTC
        )
        return [
            NewMatch(
                stage_id=season.stage_ids[stage],
                home_participation_id=season.participations[fixture.home],
                away_participation_id=season.participations[fixture.away],
                state=_state(fixture, self._venue(fixture.home)),
                observed_at=observed,
                round_id=season.rounds[stage][fixture.round],
                leg=fixture.leg,
                slot=fixture.slot,
                source_record_id=record_id,
            )
            for fixture in fixtures
        ]

    async def _updates(
        self,
        season: _Season,
        stage: str,
        states: Sequence[tuple[Fixture, MatchState, datetime]],
        record_id: uuid.UUID,
    ) -> list[NewMatch | MatchUpdate]:
        heads = await matches.match_heads_by_slot(self.session, season.stage_ids[stage])
        return [
            MatchUpdate(
                match_id=heads[fixture.slot].id,
                expected_version=heads[fixture.slot].version,
                state=state,
                observed_at=observed_at,
                source_record_id=record_id,
            )
            for fixture, state, observed_at in states
        ]

    def _played(
        self, fixture: Fixture, result: Result, at: Kickoff | None = None
    ) -> tuple[Fixture, MatchState, datetime]:
        shown = fixture if at is None else replace(fixture, kickoff=at)
        state = _state(shown, self._venue(fixture.home), **_result_changes(result))
        return fixture, state, observed_after(shown.kickoff)

    def _adjustment(
        self,
        season: _Season,
        slot: str,
        club: str,
        points: int,
        reason: str,
        on: date,
        record_id: uuid.UUID,
    ) -> NewAdjustment:
        return NewAdjustment(
            stage_id=season.stage_ids[LEAGUE_STAGE],
            participation_id=season.participations[club],
            points=points,
            reason=reason,
            effective_on=on,
            decision_uri=f"https://regulations.example/{COMPETITION_SLUG}/decisions/{slot}",
            slot=slot,
            source_record_id=record_id,
        )

    async def _root_adjustment(self, season: _Season, slot: str) -> uuid.UUID:
        found = await matches.adjustment_id_by_slot(
            self.session, season.stage_ids[LEAGUE_STAGE], slot
        )
        if found is None:  # pragma: no cover - published by an earlier step of the ledger
            raise SeedRefusedError("The demo ledger is inconsistent: an adjustment is missing.")
        return found

    async def _first_edition(self, season: _Season) -> None:
        edition = self.plan.first
        by_slot = {fixture.slot: fixture for fixture in edition.fixtures}
        postponed = by_slot[POSTPONED_2031]
        sanction_slot, sanction_club, applied, amended = SANCTION_2031

        async def fixtures(record_id: uuid.UUID) -> _Built:
            return self._fixtures(season, LEAGUE_STAGE, edition.fixtures, record_id), []

        def played(rounds: range) -> list[tuple[Fixture, MatchState, datetime]]:
            return [
                self._played(fixture, edition.results[fixture.slot])
                for fixture in edition.fixtures
                if fixture.round in rounds and fixture.slot != POSTPONED_2031
            ]

        async def results_1(record_id: uuid.UUID) -> _Built:
            return await self._updates(season, LEAGUE_STAGE, played(range(1, 20)), record_id), []

        async def results_2(record_id: uuid.UUID) -> _Built:
            postponement = (
                postponed,
                _state(postponed, self._venue(postponed.home), status=MatchStatus.POSTPONED,
                       note="Postponed: fictional storm warning."),
                observed_after(postponed.kickoff) - timedelta(hours=4),
            )  # fmt: skip
            changes = await self._updates(
                season, LEAGUE_STAGE, [*played(range(20, 39)), postponement], record_id
            )
            adjustment = self._adjustment(
                season, sanction_slot, sanction_club, applied,
                "Fictional sanction: irregular player registration.", postponed.kickoff.on,
                record_id,
            )  # fmt: skip
            return changes, [adjustment]

        async def rescheduled(record_id: uuid.UUID) -> _Built:
            moved = replace(postponed, kickoff=_rescheduled())
            state = _state(
                moved, self._venue(postponed.home), note="Rescheduled after the postponement."
            )
            changes = await self._updates(
                season, LEAGUE_STAGE,
                [(postponed, state, datetime.combine(edition.end, time(12), tzinfo=UTC))],
                record_id,
            )  # fmt: skip
            amendment = AdjustmentAmendment(
                supersedes_id=await self._root_adjustment(season, sanction_slot),
                points=amended,
                reason="Fictional appeal court increased the sanction.",
                effective_on=edition.end,
                source_record_id=record_id,
            )
            return changes, [amendment]

        async def rescheduled_played(record_id: uuid.UUID) -> _Built:
            item = self._played(postponed, edition.results[POSTPONED_2031], _rescheduled())
            return await self._updates(season, LEAGUE_STAGE, [item], record_id), []

        async def correction(record_id: uuid.UUID) -> _Built:
            fixture = by_slot[CORRECTED_2031]
            _, state, _ = self._played(fixture, corrected(edition.results[CORRECTED_2031]))
            observed = datetime.combine(edition.end + timedelta(days=7), time(12), tzinfo=UTC)
            return await self._updates(
                season, LEAGUE_STAGE, [(fixture, state, observed)], record_id
            ), []

        await self._step("2031-fixtures", fixtures)
        await self._step("2031-results-1", results_1)
        await self._step("2031-results-2", results_2)
        await self._step("2031-rescheduled", rescheduled)
        await self._step("2031-rescheduled-played", rescheduled_played)
        await self._step("2031-correction", correction, cause=ReleaseCause.CORRECTION)

    async def _second_edition(self, season: _Season) -> None:
        edition = self.plan.second
        sanction_slot, sanction_club, applied = SANCTION_2032

        async def fixtures(record_id: uuid.UUID) -> _Built:
            return self._fixtures(season, LEAGUE_STAGE, edition.fixtures, record_id), []

        def played(rounds: range) -> list[tuple[Fixture, MatchState, datetime]]:
            return [
                self._played(fixture, edition.results[fixture.slot])
                for fixture in edition.fixtures
                if fixture.round in rounds
            ]

        async def results_1(record_id: uuid.UUID) -> _Built:
            changes = await self._updates(season, LEAGUE_STAGE, played(range(1, 24)), record_id)
            adjustment = self._adjustment(
                season, sanction_slot, sanction_club, applied,
                "Fictional sanction: unpaid registration fees.",
                edition.start + timedelta(weeks=20),
                record_id,
            )  # fmt: skip
            return changes, [adjustment]

        async def results_2(record_id: uuid.UUID) -> _Built:
            return await self._updates(season, LEAGUE_STAGE, played(range(24, 47)), record_id), []

        async def revoked(record_id: uuid.UUID) -> _Built:
            revocation = AdjustmentRevocation(
                supersedes_id=await self._root_adjustment(season, sanction_slot),
                reason="Fictional appeal upheld: the fees had been paid.",
                effective_on=edition.end,
                decision_uri=f"https://regulations.example/{COMPETITION_SLUG}/decisions/{sanction_slot}-appeal",
                source_record_id=record_id,
            )
            return [], [revocation]

        async def playoff_fixtures(record_id: uuid.UUID) -> _Built:
            return self._fixtures(season, PLAYOFF_STAGE, self.plan.playoff, record_id), []

        async def playoff_results(record_id: uuid.UUID) -> _Built:
            items = [
                self._played(fixture, self.plan.playoff_results[fixture.slot])
                for fixture in self.plan.playoff
            ]
            return await self._updates(season, PLAYOFF_STAGE, items, record_id), []

        await self._step("2032-fixtures", fixtures)
        await self._step("2032-results-1", results_1)
        await self._step("2032-results-2", results_2)
        await self._step("2032-sanction-revoked", revoked)
        await self._step("2032-playoff-fixtures", playoff_fixtures)
        await self._step("2032-playoff-results", playoff_results)
