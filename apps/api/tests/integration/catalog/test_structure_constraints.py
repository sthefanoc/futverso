"""Competition structure guarantees in PostgreSQL itself, exercised with raw SQL."""

import uuid
from dataclasses import dataclass
from typing import Any, LiteralString

import psycopg
import pytest
from psycopg import errors

from tests.fixtures.catalog import REGULATION_URI

CHECKSUM = "0" * 64


def _one(connection: psycopg.Connection, query: LiteralString, params: tuple[Any, ...]) -> Any:
    row = connection.execute(query, params).fetchone()
    assert row is not None
    return row[0]


@dataclass(frozen=True)
class _Season:
    competition_id: uuid.UUID
    ruleset_id: uuid.UUID
    season_id: uuid.UUID


def _season(connection: psycopg.Connection, slug: str, label: str = "2031") -> _Season:
    competition_id = _one(
        connection,
        "INSERT INTO competition (slug, name, country_code, category) "
        "VALUES (%s, 'Liga Fictícia', 'ZZ', 'league') RETURNING id",
        (slug,),
    )
    ruleset_id = _one(
        connection,
        "INSERT INTO ruleset (competition_id, version, config, regulation_uri, checksum, "
        "effective_from) VALUES (%s, '2031-v1', '{}'::jsonb, %s, %s, '2031-01-01') "
        "RETURNING id",
        (competition_id, REGULATION_URI, CHECKSUM),
    )
    season_id = _one(
        connection,
        "INSERT INTO season (competition_id, label, status, ruleset_id) "
        "VALUES (%s, %s, 'scheduled', %s) RETURNING id",
        (competition_id, label, ruleset_id),
    )
    return _Season(competition_id, ruleset_id, season_id)


def _stage(
    connection: psycopg.Connection,
    season: _Season,
    *,
    slug: str = "fase-unica",
    sequence: int = 1,
    stage_type: str = "league",
    ruleset_id: uuid.UUID | None = None,
    competition_id: uuid.UUID | None = None,
) -> uuid.UUID:
    return _one(
        connection,
        "INSERT INTO stage (season_id, competition_id, slug, name, type, sequence, ruleset_id) "
        "VALUES (%s, %s, %s, 'Fase', %s, %s, %s) RETURNING id",
        (
            season.season_id,
            competition_id or season.competition_id,
            slug,
            stage_type,
            sequence,
            ruleset_id,
        ),
    )


def _club(connection: psycopg.Connection, slug: str) -> uuid.UUID:
    return _one(
        connection,
        "INSERT INTO club (slug, canonical_name, country_code) "
        "VALUES (%s, 'Clube Fictício', 'ZZ') RETURNING id",
        (slug,),
    )


def _participation(connection: psycopg.Connection, season: _Season, club_id: uuid.UUID) -> Any:
    return _one(
        connection,
        "INSERT INTO participation (season_id, club_id) VALUES (%s, %s) RETURNING id",
        (season.season_id, club_id),
    )


def test_stage_ruleset_override_must_belong_to_the_same_competition(
    migrated_conninfo: str,
) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        first = _season(connection, "liga-ficticia")
        second = _season(connection, "copa-imaginaria")
        with pytest.raises(errors.ForeignKeyViolation) as caught:
            _stage(connection, first, ruleset_id=second.ruleset_id)
        assert caught.value.diag.constraint_name == "fk_stage_ruleset_id_competition_id_ruleset"
        # NULL inherits the season's ruleset (MATCH SIMPLE skips the check).
        assert _stage(connection, first, ruleset_id=None)


def test_stage_competition_must_be_the_season_competition(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        first = _season(connection, "liga-ficticia")
        second = _season(connection, "copa-imaginaria")
        with pytest.raises(errors.ForeignKeyViolation) as caught:
            _stage(connection, first, competition_id=second.competition_id)
        assert caught.value.diag.constraint_name == "fk_stage_season_id_competition_id_season"


def test_membership_requires_stage_and_participation_of_the_same_season(
    migrated_conninfo: str,
) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        season_a = _season(connection, "liga-ficticia", "2031")
        season_b = _season(connection, "copa-imaginaria", "2031")
        stage_a = _stage(connection, season_a)
        participation_b = _participation(connection, season_b, _club(connection, "clube-um"))
        insert: LiteralString = (
            "INSERT INTO stage_membership (stage_id, season_id, participation_id) "
            "VALUES (%s, %s, %s)"
        )
        with pytest.raises(errors.ForeignKeyViolation) as caught:
            connection.execute(insert, (stage_a, season_a.season_id, participation_b))
        assert (
            caught.value.diag.constraint_name
            == "fk_stage_membership_participation_id_season_id_participation"
        )
        with pytest.raises(errors.ForeignKeyViolation) as caught:
            connection.execute(insert, (stage_a, season_b.season_id, participation_b))
        assert caught.value.diag.constraint_name == "fk_stage_membership_stage_id_season_id_stage"


def test_participation_with_members_cannot_be_deleted(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        season = _season(connection, "liga-ficticia")
        stage_id = _stage(connection, season)
        participation_id = _participation(connection, season, _club(connection, "clube-um"))
        connection.execute(
            "INSERT INTO stage_membership (stage_id, season_id, participation_id) "
            "VALUES (%s, %s, %s)",
            (stage_id, season.season_id, participation_id),
        )
        with pytest.raises(errors.ForeignKeyViolation):
            connection.execute("DELETE FROM participation WHERE id = %s", (participation_id,))


def test_structure_unique_constraints(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        season = _season(connection, "liga-ficticia")
        stage_id = _stage(connection, season, slug="fase-unica", sequence=1)
        club_id = _club(connection, "clube-um")
        participation_id = _participation(connection, season, club_id)
        round_insert: LiteralString = (
            "INSERT INTO round (stage_id, sequence, number, label) VALUES (%s, %s, %s, 'Rodada')"
        )
        connection.execute(round_insert, (stage_id, 1, 1))
        # Several unnumbered rounds are allowed (NULLs are distinct).
        connection.execute(round_insert, (stage_id, 2, None))
        connection.execute(round_insert, (stage_id, 3, None))
        connection.execute(
            "INSERT INTO stage_membership (stage_id, season_id, participation_id) "
            "VALUES (%s, %s, %s)",
            (stage_id, season.season_id, participation_id),
        )
        connection.execute(
            "INSERT INTO venue (slug, name, country_code) VALUES ('arena-um', 'Arena', 'ZZ')"
        )
        cases: list[tuple[LiteralString, tuple[Any, ...], str]] = [
            (
                "INSERT INTO stage (season_id, competition_id, slug, name, type, sequence) "
                "VALUES (%s, %s, 'fase-unica', 'Fase', 'league', 2)",
                (season.season_id, season.competition_id),
                "uq_stage_season_id_slug",
            ),
            (
                "INSERT INTO stage (season_id, competition_id, slug, name, type, sequence) "
                "VALUES (%s, %s, 'outra-fase', 'Fase', 'league', 1)",
                (season.season_id, season.competition_id),
                "uq_stage_season_id_sequence",
            ),
            (round_insert, (stage_id, 1, None), "uq_round_stage_id_sequence"),
            (round_insert, (stage_id, 4, 1), "uq_round_stage_id_number"),
            (
                "INSERT INTO participation (season_id, club_id) VALUES (%s, %s)",
                (season.season_id, club_id),
                "uq_participation_season_id_club_id",
            ),
            (
                "INSERT INTO stage_membership (stage_id, season_id, participation_id) "
                "VALUES (%s, %s, %s)",
                (stage_id, season.season_id, participation_id),
                "uq_stage_membership_stage_id_participation_id",
            ),
            (
                "INSERT INTO venue (slug, name, country_code) VALUES ('arena-um', 'Arena', 'ZZ')",
                (),
                "uq_venue_slug",
            ),
        ]
        for statement, params, constraint in cases:
            with pytest.raises(errors.UniqueViolation) as caught:
                connection.execute(statement, params)
            assert caught.value.diag.constraint_name == constraint, constraint


def test_structure_check_constraints(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        season = _season(connection, "liga-ficticia")
        stage_id = _stage(connection, season)
        club_id = _club(connection, "clube-um")
        participation_id = _participation(connection, season, club_id)
        stage_insert: LiteralString = (
            "INSERT INTO stage (season_id, competition_id, slug, name, type, sequence) "
            "VALUES (%s, %s, %s, %s, %s, %s)"
        )
        ids = (season.season_id, season.competition_id)
        round_insert: LiteralString = (
            "INSERT INTO round (stage_id, sequence, number, label, start_date, end_date) "
            "VALUES (%s, %s, %s, %s, %s, %s)"
        )
        venue_insert: LiteralString = (
            "INSERT INTO venue (slug, name, city, state_code, country_code) "
            "VALUES (%s, %s, %s, %s, %s)"
        )
        cases: list[tuple[LiteralString, tuple[Any, ...], str]] = [
            (stage_insert, (*ids, "Bad Slug", "Fase", "league", 2), "ck_stage_slug_format"),
            (stage_insert, (*ids, "fase-b", " ", "league", 2), "ck_stage_name_not_blank"),
            (stage_insert, (*ids, "fase-c", "Fase", "final", 2), "ck_stage_type_valid"),
            (stage_insert, (*ids, "fase-d", "Fase", "league", 0), "ck_stage_sequence_positive"),
            (
                round_insert,
                (stage_id, 0, None, "R", None, None),
                "ck_round_sequence_positive",
            ),
            (round_insert, (stage_id, 1, 0, "R", None, None), "ck_round_number_positive"),
            (round_insert, (stage_id, 1, None, " ", None, None), "ck_round_label_not_blank"),
            (
                round_insert,
                (stage_id, 1, None, "R", "2031-05-02", "2031-05-01"),
                "ck_round_date_range",
            ),
            (
                "INSERT INTO participation (season_id, club_id, status) VALUES (%s, %s, 'gone')",
                (season.season_id, _club(connection, "clube-dois")),
                "ck_participation_status_valid",
            ),
            (
                "UPDATE participation SET left_on = '2031-06-01' WHERE id = %s",
                (participation_id,),
                "ck_participation_left_on_only_when_inactive",
            ),
            (
                "INSERT INTO stage_membership (stage_id, season_id, participation_id, "
                "group_code) VALUES (%s, %s, %s, 'a')",
                (stage_id, season.season_id, participation_id),
                "ck_stage_membership_group_code_format",
            ),
            (venue_insert, ("Arena", "Arena", None, None, "ZZ"), "ck_venue_slug_format"),
            (venue_insert, ("arena-a", " ", None, None, "ZZ"), "ck_venue_name_not_blank"),
            (venue_insert, ("arena-b", "Arena", " ", None, "ZZ"), "ck_venue_city_not_blank"),
            (venue_insert, ("arena-c", "Arena", None, "a", "ZZ"), "ck_venue_state_code_format"),
            (venue_insert, ("arena-d", "Arena", None, None, "zz"), "ck_venue_country_code_format"),
        ]
        for statement, params, constraint in cases:
            with pytest.raises(errors.CheckViolation) as caught:
                connection.execute(statement, params)
            assert caught.value.diag.constraint_name == constraint, constraint


def test_withdrawn_participation_may_record_when_it_left(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        season = _season(connection, "liga-ficticia")
        participation_id = _participation(connection, season, _club(connection, "clube-um"))
        connection.execute(
            "UPDATE participation SET status = 'withdrawn', left_on = '2031-06-01' WHERE id = %s",
            (participation_id,),
        )
        row = connection.execute(
            "SELECT status, left_on::text FROM participation WHERE id = %s", (participation_id,)
        ).fetchone()
        assert row == ("withdrawn", "2031-06-01")
