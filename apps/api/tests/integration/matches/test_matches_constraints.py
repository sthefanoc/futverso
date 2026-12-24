"""The database enforces ADR-008 on its own: raw SQL cannot rewrite history."""

import uuid
from typing import LiteralString

import psycopg
import pytest
from psycopg import errors
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.matches.builders import create_match, finished, make_league, publish, update


async def _two_matches(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    league = await make_league(session)
    a, b, c, d = league.members
    first = await create_match(session, league.stage_id, a, b)
    await publish(session, update(first, 1, finished(2, 0)))
    second = await create_match(session, league.stage_id, c, d)
    return first, second


def _execute_and_commit(
    connection: psycopg.Connection, statement: LiteralString, params: tuple[object, ...]
) -> None:
    connection.execute(statement, params)
    connection.commit()  # deferred checks run here


def _rejected(conninfo: str, statement: LiteralString, params: tuple[object, ...]) -> str:
    """Runs ``statement`` and COMMIT; returns the error message."""
    with psycopg.connect(conninfo) as connection:
        with pytest.raises(errors.IntegrityError) as caught:
            _execute_and_commit(connection, statement, params)
        connection.rollback()
    return str(caught.value)


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("UPDATE dataset_release SET note = 'x' WHERE version = 1", "immutable"),
        ("DELETE FROM dataset_release WHERE version = 3", "immutable"),
        ("UPDATE match_revision SET home_goals = 3 WHERE match_id = %s", "immutable"),
        ("DELETE FROM match_revision WHERE match_id = %s", "immutable"),
        ("DELETE FROM match WHERE id = %s", "cannot be deleted"),
        ("UPDATE match SET slot = 'outro' WHERE id = %s", "identity is immutable"),
        (
            "UPDATE match SET home_participation_id = away_participation_id,"
            " away_participation_id = home_participation_id WHERE id = %s",
            "identity is immutable",
        ),
        ("UPDATE match SET current_version = 1 WHERE id = %s", "only moves forward"),
        (
            "UPDATE match SET current_version = 3, status = 'live' WHERE id = %s",
            "projection is inconsistent",
        ),
    ],
)
async def test_history_cannot_be_rewritten(
    session: AsyncSession, migrated_conninfo: str, statement: LiteralString, message: str
) -> None:
    first, _ = await _two_matches(session)
    params = (first,) if "%s" in statement else ()
    assert message in _rejected(migrated_conninfo, statement, params)


async def test_projection_copies_must_match_the_revision(
    session: AsyncSession, migrated_conninfo: str
) -> None:
    first, _ = await _two_matches(session)
    message = _rejected(
        migrated_conninfo,
        "UPDATE match SET current_version = current_version + 1, status = 'live',"
        " current_revision_id = current_revision_id WHERE id = %s",
        (first,),
    )
    assert "projection is inconsistent" in message


async def test_a_new_revision_must_move_the_pointer(
    session: AsyncSession, migrated_conninfo: str
) -> None:
    first, _ = await _two_matches(session)
    statement: LiteralString = """
        WITH release AS (
            INSERT INTO dataset_release (version, cause, created_by) VALUES (4, 'manual', 'test')
        )
        INSERT INTO match_revision (match_id, version, dataset_version, status, time_precision,
            observed_at, checksum)
        VALUES (%s, 3, 4, 'postponed', 'unknown', now(), repeat('a', 64))
    """
    assert "projection is inconsistent" in _rejected(migrated_conninfo, statement, (first,))


async def test_the_pointer_cannot_name_another_matchs_revision(
    session: AsyncSession, migrated_conninfo: str
) -> None:
    first, second = await _two_matches(session)
    statement: LiteralString = """
        UPDATE match SET current_version = current_version + 1,
            current_revision_id = (SELECT current_revision_id FROM match WHERE id = %s)
        WHERE id = %s
    """
    message = _rejected(migrated_conninfo, statement, (second, first))
    assert "fk_match_current_revision_id_id_match_revision" in message


async def test_score_checks(session: AsyncSession, migrated_conninfo: str) -> None:
    first, _ = await _two_matches(session)
    insert: LiteralString = """
        WITH release AS (
            INSERT INTO dataset_release (version, cause, created_by) VALUES (4, 'manual', 'test')
        )
        INSERT INTO match_revision (match_id, version, dataset_version, status, time_precision,
            observed_at, checksum, home_goals, away_goals, home_penalties, away_penalties, counted)
        VALUES (%s, 3, 4, %s, 'unknown', now(), repeat('a', 64), %s, %s, %s, %s, %s)
    """
    for values, constraint in [
        (("finished", None, None, None, None, False), "ck_match_revision_finished_has_goals"),
        (("finished", 1, None, None, None, False), "ck_match_revision_regular_goals_paired"),
        (("finished", -1, 0, None, None, False), "ck_match_revision_goals_non_negative"),
        (("finished", 1, 1, 3, 3, False), "ck_match_revision_finished_shootout_has_winner"),
        (("scheduled", 0, 0, None, None, False), "ck_match_revision_no_score_before_play"),
        (("live", 1, 0, None, None, True), "ck_match_revision_counted_only_for_results"),
        (("postponed", None, None, 4, 3, False), "ck_match_revision_no_score_before_play"),
        (("live", None, None, 4, 3, False), "ck_match_revision_penalties_require_regular"),
    ]:
        assert constraint in _rejected(migrated_conninfo, insert, (first, *values)), constraint


async def test_releases_and_revisions_can_be_truncated_by_the_test_harness(
    session: AsyncSession, migrated_conninfo: str
) -> None:
    await _two_matches(session)
    with psycopg.connect(migrated_conninfo) as connection:
        connection.execute(  # match and dataset_release are referenced by ingestion
            "TRUNCATE dataset_release, match, match_revision, point_adjustment,"
            " staging_reconciliation, ingestion_issue, staging_record"
        )
