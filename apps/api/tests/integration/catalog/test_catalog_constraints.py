"""Database-level guarantees, exercised with raw SQL (no application code involved)."""

import json
import uuid
from typing import LiteralString

import psycopg
import pytest
from psycopg import errors

from tests.fixtures.catalog import REGULATION_URI

CHECKSUM = "0" * 64


def _competition(connection: psycopg.Connection, slug: str = "liga-ficticia") -> uuid.UUID:
    row = connection.execute(
        "INSERT INTO competition (slug, name, country_code, category) "
        "VALUES (%s, 'Liga Fictícia', 'ZZ', 'league') RETURNING id",
        (slug,),
    ).fetchone()
    assert row is not None
    return row[0]


def _ruleset(
    connection: psycopg.Connection,
    competition_id: uuid.UUID,
    *,
    config: str = '{"schema_version": 1}',
    checksum: str = CHECKSUM,
    uri: str = REGULATION_URI,
    version: str = "2031-v1",
) -> uuid.UUID:
    row = connection.execute(
        "INSERT INTO ruleset (competition_id, version, config, regulation_uri, checksum, "
        "effective_from) VALUES (%s, %s, %s::jsonb, %s, %s, '2031-01-01') RETURNING id",
        (competition_id, version, config, uri, checksum),
    ).fetchone()
    assert row is not None
    return row[0]


def test_ruleset_rows_cannot_be_updated_or_deleted(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        ruleset_id = _ruleset(connection, _competition(connection))
        for statement in (
            "UPDATE ruleset SET version = '2031-v2' WHERE id = %s",
            "UPDATE ruleset SET config = '{}'::jsonb WHERE id = %s",
            "DELETE FROM ruleset WHERE id = %s",
        ):
            with pytest.raises(errors.IntegrityConstraintViolation) as caught:
                connection.execute(statement, (ruleset_id,))
            assert caught.value.sqlstate == "23000"
        row = connection.execute("SELECT version FROM ruleset WHERE id = %s", (ruleset_id,))
        assert row.fetchone() == ("2031-v1",)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"config": "[1, 2]"}, "ck_ruleset_config_is_object"),
        ({"checksum": "Z" * 64}, "ck_ruleset_checksum_format"),
        ({"uri": "http://regulations.example/x.pdf"}, "ck_ruleset_regulation_uri_https"),
        ({"uri": "javascript:alert(1)"}, "ck_ruleset_regulation_uri_https"),
        ({"version": "V1 final"}, "ck_ruleset_version_format"),
    ],
)
def test_ruleset_check_constraints(
    migrated_conninfo: str, overrides: dict[str, str], constraint: str
) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        competition_id = _competition(connection)
        with pytest.raises(errors.CheckViolation) as caught:
            _ruleset(connection, competition_id, **overrides)  # pyright: ignore[reportArgumentType]
        assert caught.value.diag.constraint_name == constraint


def test_season_ruleset_must_belong_to_the_same_competition(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        first = _competition(connection, "liga-ficticia")
        second = _competition(connection, "copa-imaginaria")
        foreign_ruleset = _ruleset(connection, second)
        with pytest.raises(errors.ForeignKeyViolation) as caught:
            connection.execute(
                "INSERT INTO season (competition_id, label, status, ruleset_id) "
                "VALUES (%s, '2031', 'scheduled', %s)",
                (first, foreign_ruleset),
            )
        assert caught.value.diag.constraint_name == "fk_season_ruleset_id_competition_id_ruleset"


def test_alias_is_not_globally_unique_but_unique_per_club(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        clubs = [
            connection.execute(
                "INSERT INTO club (slug, canonical_name, country_code) "
                "VALUES (%s, 'Estrela Fictícia FC', 'ZZ') RETURNING id",
                (slug,),
            ).fetchone()
            for slug in ("estrela-ficticia-aa", "estrela-ficticia-bb")
        ]
        insert = (
            "INSERT INTO club_alias (club_id, name, normalized_name) "
            "VALUES (%s, 'Estrela', 'estrela')"
        )
        for club in clubs:
            assert club is not None
            connection.execute(insert, (club[0],))
        assert clubs[0] is not None
        # NULLS NOT DISTINCT: a second open-ended alias for the same club conflicts.
        with pytest.raises(errors.UniqueViolation) as caught:
            connection.execute(insert, (clubs[0][0],))
        assert (
            caught.value.diag.constraint_name == "uq_club_alias_club_id_normalized_name_valid_from"
        )


def test_catalog_indexes_exist(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        rows = connection.execute(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'club_alias'"
        ).fetchall()
    definitions = dict(rows)
    assert "ix_club_alias_normalized_name" in definitions
    assert "UNIQUE" not in definitions["ix_club_alias_normalized_name"]


def test_check_constraints_reject_bad_rows(migrated_conninfo: str) -> None:
    cases: list[tuple[LiteralString, str]] = [
        (
            "INSERT INTO competition (slug, name, country_code, category) "
            "VALUES ('Bad Slug', 'x', 'ZZ', 'league')",
            "ck_competition_slug_format",
        ),
        (
            "INSERT INTO competition (slug, name, country_code, category) "
            "VALUES ('ok', '  ', 'ZZ', 'league')",
            "ck_competition_name_not_blank",
        ),
        (
            "INSERT INTO competition (slug, name, country_code, category) "
            "VALUES ('ok', 'x', 'zz', 'league')",
            "ck_competition_country_code_format",
        ),
        (
            "INSERT INTO competition (slug, name, country_code, category, level) "
            "VALUES ('ok', 'x', 'ZZ', 'league', 0)",
            "ck_competition_level_positive",
        ),
        (
            "INSERT INTO competition (slug, name, country_code, category) "
            "VALUES ('ok', 'x', 'ZZ', 'friendly')",
            "ck_competition_category_valid",
        ),
        (
            "INSERT INTO club (slug, canonical_name, country_code, state_code) "
            "VALUES ('ok', 'x', 'ZZ', 'a-b')",
            "ck_club_state_code_format",
        ),
    ]
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        for statement, constraint in cases:
            with pytest.raises(errors.CheckViolation) as caught:
                connection.execute(statement)
            assert caught.value.diag.constraint_name == constraint


def test_stored_config_is_jsonb_object(migrated_conninfo: str) -> None:
    with psycopg.connect(migrated_conninfo, autocommit=True) as connection:
        ruleset_id = _ruleset(connection, _competition(connection), config=json.dumps({"a": 1}))
        row = connection.execute(
            "SELECT jsonb_typeof(config) FROM ruleset WHERE id = %s", (ruleset_id,)
        ).fetchone()
    assert row == ("object",)
