"""The demo seed on PostgreSQL: counts, idempotency, concurrency, dry run and fiction."""

import asyncio
import io
import json
import re
from collections.abc import Iterator
from typing import Any, LiteralString

import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from futverso.cli import admin
from futverso.core.config import Settings
from futverso.seed.demo import STEPS, SeedReport, seed_demo
from tests.integration.conftest import TRUNCATE_ALL, libpq_conninfo

COUNTS = """
SELECT (SELECT count(*) FROM club), (SELECT count(*) FROM match),
       (SELECT count(*) FROM match_revision), (SELECT count(*) FROM dataset_release),
       (SELECT count(*) FROM point_adjustment), (SELECT count(*) FROM outbox_event),
       (SELECT count(*) FROM ruleset), (SELECT count(*) FROM external_mapping)
"""
SEEDED = (28, 934, 1871, 12, 4, 12, 3, 28)
EMPTY = (0, 0, 0, 0, 0, 0, 0, 0)
FICTIONAL_URL = re.compile(r"https://([a-z0-9-]+\.)*example(/.*)?")


def _settings(url: str) -> Settings:
    return Settings(APP_ENV="test", DATABASE_URL=SecretStr(url))


def cli(url: str, *argv: str) -> tuple[int, dict[str, Any]]:
    out, err = io.StringIO(), io.StringIO()
    code = admin.main(list(argv), stdout=out, stderr=err, settings_factory=lambda: _settings(url))
    return code, json.loads(out.getvalue())


def counts(conninfo: str) -> tuple[int, ...]:
    with psycopg.connect(conninfo) as connection:
        row = connection.execute(COUNTS).fetchone()
    assert row is not None
    return tuple(row)


async def _concurrent_seeds(url: str) -> list[SeedReport]:
    engines = [create_async_engine(url, hide_parameters=True) for _ in range(2)]
    try:

        async def one(index: int) -> SeedReport:
            async with admin.admin_session(engines[index], dry_run=False) as session:
                return await seed_demo(session, app_env="test")

        return list(await asyncio.gather(one(0), one(1)))
    finally:
        for engine in engines:
            await engine.dispose()


@pytest.fixture(scope="module")
def seeded(migrated_database_url: str) -> Iterator[tuple[str, str, list[SeedReport]]]:
    """Two concurrent seeds into the (empty) migrated database, once for the module."""
    conninfo = libpq_conninfo(make_url(migrated_database_url))
    with psycopg.connect(conninfo, autocommit=True) as connection:
        connection.execute(TRUNCATE_ALL)
    reports = asyncio.run(_concurrent_seeds(migrated_database_url))
    yield migrated_database_url, conninfo, reports
    with psycopg.connect(conninfo, autocommit=True) as connection:
        connection.execute(TRUNCATE_ALL)


def test_concurrent_seeds_publish_once(seeded: tuple[str, str, list[SeedReport]]) -> None:
    _, conninfo, reports = seeded
    first, second = sorted(reports, key=lambda report: -len(report.published))
    assert [item.step for item in first.published] == list(STEPS)
    assert [item.version for item in first.published] == list(range(1, 13))
    assert second.published == []
    assert second.skipped_steps == list(STEPS)
    assert dict(second.created) == {}
    assert counts(conninfo) == SEEDED
    assert sum(item.match_revisions for item in first.published) == 1871
    assert sum(item.point_adjustments for item in first.published) == 4


def test_a_second_run_writes_nothing(seeded: tuple[str, str, list[SeedReport]]) -> None:
    url, conninfo, _ = seeded
    code, body = cli(url, "seed-demo")
    assert code == 0
    assert body["result"]["releases"] == []
    assert body["result"]["created"] == {}
    assert counts(conninfo) == SEEDED


def test_seeded_seasons_pass_the_structure_check(
    seeded: tuple[str, str, list[SeedReport]],
) -> None:
    url, conninfo, _ = seeded
    for label in ("2031", "2032", "2033"):
        code, body = cli(url, "validate-rules", "--season", f"liga-ficticia-demo/{label}")
        assert code == 0, body
        assert body["result"]["season"]["issues"] == []
    # 2033 is structure only: its fixtures arrive through the packaged feed (ADR-025).
    with psycopg.connect(conninfo) as connection:
        row = connection.execute(
            "SELECT se.status, count(m.id) FROM season se LEFT JOIN match m ON m.season_id = se.id"
            " WHERE se.label = '2033' GROUP BY se.status"
        ).fetchone()
    assert row == ("scheduled", 0)


def test_every_country_is_zz_and_every_url_is_fictional(
    seeded: tuple[str, str, list[SeedReport]],
) -> None:
    _, conninfo, _ = seeded
    with psycopg.connect(conninfo) as connection:
        countries = {
            row[0]
            for row in connection.execute(
                "SELECT country_code FROM competition UNION SELECT country_code FROM club"
                " UNION SELECT country_code FROM venue"
            )
        }
        urls = [
            row[0]
            for row in connection.execute(
                "SELECT regulation_uri FROM ruleset"
                " UNION ALL SELECT homepage_url FROM source UNION ALL SELECT terms_url FROM source"
                " UNION ALL SELECT decision_uri FROM point_adjustment"
                " UNION ALL SELECT reference_uri FROM source_record"
            )
            if row[0] is not None
        ]
        synthetic = connection.execute("SELECT bool_and(is_synthetic) FROM source").fetchone()
    assert countries == {"ZZ"}
    assert len(urls) >= 5
    assert all(FICTIONAL_URL.fullmatch(url) for url in urls), urls
    assert synthetic == (True,)


def test_seeded_history(seeded: tuple[str, str, list[SeedReport]]) -> None:
    _, conninfo, _ = seeded
    with psycopg.connect(conninfo) as connection:

        def one(query: LiteralString) -> tuple[Any, ...]:
            row = connection.execute(query).fetchone()
            assert row is not None
            return tuple(row)

        # Every revision and adjustment names its (synthetic) source record.
        assert one(
            "SELECT count(*) FILTER (WHERE source_record_id IS NULL) FROM match_revision"
        ) == (0,)
        assert one(
            "SELECT count(*) FILTER (WHERE source_record_id IS NULL) FROM point_adjustment"
        ) == (0,)
        # Causes: eleven seed releases and one correction, all by the seed actor.
        assert one(
            "SELECT count(*) FILTER (WHERE cause = 'seed'),"
            " count(*) FILTER (WHERE cause = 'correction'), min(created_by), max(created_by)"
            " FROM dataset_release"
        ) == (11, 1, "seed:demo", "seed:demo")
        # The postponed match has four revisions: fixture, postponed, rescheduled, played.
        assert one(
            "SELECT array_agg(r.status ORDER BY r.version) FROM match m"
            " JOIN match_revision r ON r.match_id = m.id"
            " JOIN stage s ON s.id = m.stage_id JOIN season se ON se.id = s.season_id"
            " WHERE se.label = '2031' AND m.slot = 'r30-m01'"
        ) == (["scheduled", "postponed", "scheduled", "finished"],)
        # The corrected match: three revisions, the last one a goal more for the home side.
        rows = connection.execute(
            "SELECT r.home_goals, r.away_goals, r.dataset_version FROM match m"
            " JOIN match_revision r ON r.match_id = m.id"
            " JOIN stage s ON s.id = m.stage_id JOIN season se ON se.id = s.season_id"
            " WHERE se.label = '2031' AND m.slot = 'r10-m03' ORDER BY r.version"
        ).fetchall()
        assert len(rows) == 3
        assert rows[2][0] == rows[1][0] + 1
        assert rows[2][1] == rows[1][1]
        # Awarded, counted, with a score.
        assert one(
            "SELECT r.status, r.home_goals, r.away_goals, r.counted FROM match m"
            " JOIN match_revision r ON r.id = m.current_revision_id"
            " JOIN stage s ON s.id = m.stage_id JOIN season se ON se.id = s.season_id"
            " WHERE se.label = '2032' AND m.slot = 'r40-m02'"
        ) == ("awarded", 3, 0, True)
        # The playoff's second leg: extra time and a shoot-out.
        assert one(
            "SELECT m.leg, r.home_extra_time_goals, r.away_extra_time_goals,"
            " r.home_penalties, r.away_penalties FROM match m"
            " JOIN match_revision r ON r.id = m.current_revision_id"
            " WHERE m.slot = 'volta'"
        ) == (2, 0, 0, 4, 3)
        # Date-only fixtures exist; nothing is left scheduled.
        assert one("SELECT count(*) > 0 FROM match WHERE time_precision = 'date_only'") == (True,)
        assert one("SELECT count(*) FROM match WHERE status NOT IN ('finished', 'awarded')") == (0,)
        # Adjustments: 2031 applied then amended; 2032 applied then revoked.
        assert one(
            "SELECT array_agg(action || ':' || coalesce(points::text, '-')"
            " ORDER BY dataset_version) FROM point_adjustment"
        ) == (["apply:-3", "apply:-6", "apply:-4", "revoke:-"],)
        # Homonyms and the seeded aliases.
        assert one("SELECT count(*) FROM club WHERE canonical_name = 'Esporte Clube Lumiara'") == (
            2,
        )
        assert one("SELECT count(*) FROM club_alias") == (4,)
        # Events: one per release, versions 1 to 12.
        assert one(
            "SELECT array_agg(dataset_version ORDER BY dataset_version) FROM outbox_event"
        ) == (list(range(1, 13)),)


def test_every_match_is_within_its_season(seeded: tuple[str, str, list[SeedReport]]) -> None:
    _, conninfo, _ = seeded
    with psycopg.connect(conninfo) as connection:
        row = connection.execute(
            "SELECT count(*) FROM match m JOIN season s ON s.id = m.season_id"
            " WHERE m.local_date NOT BETWEEN s.start_date AND s.end_date"
        ).fetchone()
    assert row == (0,)
