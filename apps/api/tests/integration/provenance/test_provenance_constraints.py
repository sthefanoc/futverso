"""Provenance triggers and CHECKs, driven through raw SQL (02.4a, ADR-018).

Every guard raises SQLSTATE 23000 (integrity_constraint_violation); CHECKs raise 23514
and the partial unique index 23505. Each statement runs in its own transaction.
"""

import uuid
from collections.abc import Iterator
from typing import LiteralString, cast

import psycopg
import pytest

GUARD = "23000"
CHECK = "23514"
UNIQUE = "23505"
SOURCE = (
    "INSERT INTO source (slug, name, kind, is_synthetic, homepage_url)"
    " VALUES (%s, 'Fonte', 'dataset', true, 'https://dados.example/') RETURNING id"
)
RECORD = (
    "INSERT INTO source_record (source_id, record_type, external_id, checksum, acquired_at,"
    " payload) VALUES (%s, 'match', %s, repeat('a', 64), '2031-08-09T02:00:00Z', %s)"
    " RETURNING id"
)
MAPPING = (
    "INSERT INTO external_mapping (source_id, entity_type, external_id, canonical_id,"
    " proposed_by) VALUES (%s, 'club', 'clube-1', %s, 'ingestao:teste') RETURNING id"
)
REVIEW = "reviewed_by = 'admin:teste', reviewed_at = now()"


def _one(connection: psycopg.Connection, statement: str, *params: object) -> uuid.UUID:
    row = connection.execute(cast(LiteralString, statement), params).fetchone()
    assert row is not None
    return row[0]


def _fails(connection: psycopg.Connection, sqlstate: str, statement: str, *params: object) -> None:
    """``statement`` is built from literals in this file only (test SQL, never input)."""
    with pytest.raises(psycopg.Error) as caught:
        connection.execute(cast(LiteralString, statement), params)
    assert caught.value.sqlstate == sqlstate, caught.value


@pytest.fixture
def connection(migrated_conninfo: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_conninfo, autocommit=True) as conn:
        yield conn


def test_source_is_never_deleted_and_its_identity_is_immutable(
    connection: psycopg.Connection,
) -> None:
    source = _one(connection, SOURCE, "fonte-a")
    _fails(connection, GUARD, "DELETE FROM source WHERE id = %s", source)
    for change in ("slug = 'fonte-b'", "kind = 'api'", "is_synthetic = false"):
        _fails(connection, GUARD, f"UPDATE source SET {change} WHERE id = %s", source)  # noqa: S608
    connection.execute("UPDATE source SET name = 'Fonte A' WHERE id = %s", (source,))


def test_source_checks(connection: psycopg.Connection) -> None:
    source = _one(connection, SOURCE, "fonte-c")
    for change in (
        "allows_storage = true",  # uses require approval
        "licence_status = 'aprovado'",
        "homepage_url = 'https://dados.invalid/'",  # synthetic sources: .example only
        "terms_reviewed_by = 'admin:teste'",  # review date and reviewer are paired
        "raw_retention_days = -1",
    ):
        _fails(connection, CHECK, f"UPDATE source SET {change} WHERE id = %s", source)  # noqa: S608
    real = _one(
        connection,
        "INSERT INTO source (slug, name, kind) VALUES ('fonte-real', 'Fonte', 'api') RETURNING id",
    )
    _fails(  # a non-synthetic source is approved only after its terms are reviewed
        connection, CHECK, "UPDATE source SET licence_status = 'approved' WHERE id = %s", real
    )


def test_source_record_only_allows_purging_its_payload(connection: psycopg.Connection) -> None:
    source = _one(connection, SOURCE, "fonte-d")
    record = _one(connection, RECORD, source, "partida-1", '{"a": 1}')
    bare = _one(connection, RECORD, source, "partida-2", None)
    _fails(connection, GUARD, "DELETE FROM source_record WHERE id = %s", record)
    for change in (
        "checksum = repeat('b', 64)",
        "external_id = 'partida-3'",
        "payload = '{\"a\": 2}'",
        "payload = NULL",  # a purge must also stamp payload_purged_at
        "payload_purged_at = now()",  # ...and drop the payload
    ):
        _fails(connection, GUARD, f"UPDATE source_record SET {change} WHERE id = %s", record)  # noqa: S608
    _fails(  # nothing to purge
        connection,
        GUARD,
        "UPDATE source_record SET payload_purged_at = now() WHERE id = %s",
        bare,
    )
    purge = "UPDATE source_record SET payload = NULL, payload_purged_at = now() WHERE id = %s"
    connection.execute(purge, (record,))
    _fails(connection, GUARD, purge, record)  # once
    _fails(
        connection,
        GUARD,
        "UPDATE source_record SET payload = '{}', payload_purged_at = NULL WHERE id = %s",
        record,
    )


def test_source_record_checks(connection: psycopg.Connection) -> None:
    source = _one(connection, SOURCE, "fonte-e")
    _fails(connection, CHECK, RECORD, source, "partida-1", "[1, 2]")  # objects only
    _fails(connection, CHECK, RECORD, source, " partida", None)
    _fails(connection, CHECK, RECORD, source, "partida\n1", None)
    _one(connection, RECORD, source, "partida-1", None)
    _fails(connection, UNIQUE, RECORD, source, "partida-1", None)
    insert = (
        "INSERT INTO source_record (source_id, record_type, external_id, checksum, acquired_at,"
        " reference_uri) VALUES (%s, 'match', 'partida-9', repeat('c', 64),"
        " '2031-08-09T02:00:00Z', %s)"
    )
    for uri in ("https://u:p@dados.example/", "https://dados.example/#x", "http://dados.example/"):
        _fails(connection, CHECK, insert, source, uri)


def test_mapping_lifecycle_is_guarded(connection: psycopg.Connection) -> None:
    source = _one(connection, SOURCE, "fonte-f")
    mapping = _one(connection, MAPPING, source, uuid.uuid4())
    _fails(connection, GUARD, "DELETE FROM external_mapping WHERE id = %s", mapping)
    _fails(connection, UNIQUE, MAPPING, source, uuid.uuid4())  # one active mapping per key
    update = "UPDATE external_mapping SET {} WHERE id = %s"
    _fails(connection, GUARD, update.format("canonical_id = gen_random_uuid()"), mapping)
    _fails(connection, GUARD, update.format("note = 'Sem mudança de status'"), mapping)
    _fails(connection, GUARD, update.format(f"status = 'retired', {REVIEW}"), mapping)
    _fails(connection, CHECK, update.format("status = 'confirmed'"), mapping)  # unreviewed

    connection.execute(update.format(f"status = 'confirmed', {REVIEW}"), (mapping,))
    _fails(connection, UNIQUE, MAPPING, source, uuid.uuid4())
    for status in ("proposed", "rejected", "confirmed"):
        _fails(connection, GUARD, update.format(f"status = '{status}', {REVIEW}"), mapping)
    connection.execute(update.format(f"status = 'retired', {REVIEW}"), (mapping,))
    _fails(connection, GUARD, update.format(f"status = 'confirmed', {REVIEW}"), mapping)

    rejected = _one(connection, MAPPING, source, uuid.uuid4())  # the key is free again
    connection.execute(update.format(f"status = 'rejected', {REVIEW}"), (rejected,))
    _fails(connection, GUARD, update.format(f"status = 'confirmed', {REVIEW}"), rejected)
    _one(connection, MAPPING, source, uuid.uuid4())
