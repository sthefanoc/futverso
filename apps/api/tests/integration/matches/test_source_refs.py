"""``source_refs`` on the match API (task 03.4b, ADR-025). Fictional data only."""

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.main import create_app
from futverso.modules.matches import repository
from futverso.modules.matches.models import ReleaseCause
from futverso.modules.matches.service import MatchUpdate, NewMatch
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import LicenceStatus, Source, SourceKind
from futverso.modules.provenance.service import SourceUses
from tests.conftest import SettingsFactory, running_client
from tests.integration.matches.builders import (
    OBSERVED,
    create_match,
    finished,
    make_league,
    publish,
    scheduled,
)

ACQUIRED = datetime(2031, 8, 9, 2, 0, tzinfo=UTC)
NOW = datetime(2031, 8, 9, 3, 0, tzinfo=UTC)
TERMS = "https://{}.example/termos-internos"
PRIVATE_NOTE = "nota-interna-de-licenca"


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


async def _source(session: AsyncSession, slug: str, attribution: str | None) -> Source:
    return await provenance.register_source(
        session,
        slug=slug,
        name=f"Fonte {slug}",
        kind=SourceKind.DATASET,
        homepage_url=f"https://{slug}.example/",
        terms_url=TERMS.format(slug),
        attribution=attribution,
        is_synthetic=True,
        synthetic_uses=SourceUses(storage=True, display=True),
    )


async def _record(
    session: AsyncSession,
    source: Source,
    external_id: str,
    goals: int,
    *,
    record_type: str = "match",
    uri: str | None = None,
) -> uuid.UUID:
    record = await provenance.record_observation(
        session,
        source_id=source.id,
        record_type=record_type,
        external_id=external_id,
        acquired_at=ACQUIRED,
        payload={"placar-secreto": goals, "partida": external_id},
        reference_uri=uri,
        now=NOW,
    )
    return record.id


async def _ingest(
    session: AsyncSession, match_id: uuid.UUID, version: int, goals: int, record_id: uuid.UUID
) -> None:
    result = await publish(
        session,
        MatchUpdate(
            match_id=match_id, expected_version=version, state=finished(goals, 0),
            observed_at=OBSERVED, source_record_id=record_id,
        ),
        cause=ReleaseCause.INGESTION if version == 1 else ReleaseCause.CORRECTION,
    )  # fmt: skip
    assert result.release is not None


async def _history(session: AsyncSession) -> tuple[uuid.UUID, Source, Source]:
    """A match at version 4: manual (v1), source A (v2), source B (v3), source A again (v4).

    A release-level record of A (``demo_release``) backs nothing: it is never a ref.
    """
    league = await make_league(session, clubs=2)
    alfa = await _source(session, "fonte-alfa", "Dados fictícios Alfa")
    beta = await _source(session, "fonte-beta", None)
    match_id = await create_match(
        session, league.stage_id, league.members[0], league.members[1], scheduled()
    )
    uri = "https://fonte-alfa.example/partidas/a-1"
    await _ingest(session, match_id, 1, 1, await _record(session, alfa, "a-1", 1, uri=uri))
    await _ingest(session, match_id, 2, 2, await _record(session, beta, "b-9", 2))
    latest = "https://fonte-alfa.example/partidas/a-1/v2"
    await _ingest(session, match_id, 3, 3, await _record(session, alfa, "a-1", 3, uri=latest))
    release = await _record(session, alfa, "lote-1", 0, record_type="demo_release")
    await _ingest(session, match_id, 4, 4, release)
    return match_id, alfa, beta


EXPECTED = [
    {
        "source": "fonte-alfa",
        "external_id": "a-1",
        "reference_uri": "https://fonte-alfa.example/partidas/a-1/v2",
        "attribution": "Dados fictícios Alfa",
        "version": 4,
    },
    {
        "source": "fonte-beta",
        "external_id": "b-9",
        "reference_uri": None,
        "attribution": None,
        "version": 3,
    },
]


async def test_refs_come_from_published_revisions(
    session: AsyncSession, client: AsyncClient
) -> None:
    match_id, _, _ = await _history(session)
    detail = (await client.get(f"/api/v1/matches/{match_id}")).json()
    assert detail["revision"]["version"] == 5
    assert detail["source_refs"] == EXPECTED
    listed = (await client.get("/api/v1/matches")).json()["items"]
    assert [item["source_refs"] for item in listed] == [EXPECTED]


async def test_a_manual_match_has_no_refs(session: AsyncSession, client: AsyncClient) -> None:
    league = await make_league(session, clubs=2)
    match_id = await create_match(
        session, league.stage_id, league.members[0], league.members[1], scheduled()
    )
    assert (await client.get(f"/api/v1/matches/{match_id}")).json()["source_refs"] == []


async def test_display_off_or_rejection_hides_the_source_but_not_the_match(
    session: AsyncSession, client: AsyncClient
) -> None:
    match_id, alfa, beta = await _history(session)
    await provenance.review_source_terms(
        session, source_id=alfa.id, status=LicenceStatus.APPROVED, reviewed_by="admin:teste",
        reviewed_on=date(2031, 8, 10), uses=SourceUses(storage=True),
    )  # fmt: skip
    body = (await client.get(f"/api/v1/matches/{match_id}")).json()
    assert body["source_refs"] == EXPECTED[1:]
    await provenance.review_source_terms(
        session, source_id=beta.id, status=LicenceStatus.REJECTED, reviewed_by="admin:teste",
        reviewed_on=date(2031, 8, 10),
    )  # fmt: skip
    body = (await client.get(f"/api/v1/matches/{match_id}")).json()
    assert body["id"] == str(match_id)
    assert body["revision"]["version"] == 5
    assert body["source_refs"] == []


async def test_refs_never_run_ahead_of_the_revision_shown(session: AsyncSession) -> None:
    match_id, _, _ = await _history(session)
    links = await repository.revision_record_links(session, [(match_id, 2)])
    assert [version for _, _, version in links] == [2]
    links = await repository.revision_record_links(session, [(match_id, 5)])
    assert sorted(version for _, _, version in links) == [2, 3, 4, 5]
    assert await repository.revision_record_links(session, []) == []


async def test_nothing_private_is_serialized(session: AsyncSession, client: AsyncClient) -> None:
    match_id, alfa, _ = await _history(session)
    await provenance.review_source_terms(
        session, source_id=alfa.id, status=LicenceStatus.APPROVED, reviewed_by="admin:teste",
        reviewed_on=date(2031, 8, 10), uses=SourceUses(storage=True, display=True),
        attribution="Dados fictícios Alfa", note=PRIVATE_NOTE,
    )  # fmt: skip
    body = json.dumps((await client.get(f"/api/v1/matches/{match_id}")).json())
    for secret in ("placar-secreto", "termos-internos", PRIVATE_NOTE, "checksum", "payload"):
        assert secret not in body
    rows = await session.execute(text("SELECT id::text, checksum FROM source_record"))
    for record_id, digest in rows:
        assert record_id not in body
        assert digest not in body


@contextmanager
def _statements() -> Iterator[list[str]]:
    seen: list[str] = []

    def count(*args: Any) -> None:
        seen.append(args[2])

    event.listen(Engine, "before_cursor_execute", count)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", count)


async def test_the_statement_count_does_not_grow_with_the_page(
    session: AsyncSession, client: AsyncClient
) -> None:
    league = await make_league(session, clubs=6)
    alfa = await _source(session, "fonte-alfa", None)
    pairs = [(h, a) for h in league.members for a in league.members if h != a]
    changes = [
        NewMatch(
            stage_id=league.stage_id, home_participation_id=home, away_participation_id=away,
            state=scheduled(), observed_at=OBSERVED,
            source_record_id=await _record(session, alfa, f"a-{index}", index),
        )
        for index, (home, away) in enumerate(pairs)
    ]  # fmt: skip
    await publish(session, *changes, cause=ReleaseCause.INGESTION)
    counts: dict[int, int] = {}
    for limit in (1, 100):
        with _statements() as seen:
            body = (await client.get("/api/v1/matches", params={"limit": limit})).json()
        assert all(len(item["source_refs"]) == 1 for item in body["items"])
        counts[limit] = len(seen)
        print(f"\nlimit={limit}: {len(seen)} statements")  # recorded in the PR
    assert len(pairs) == 30
    assert counts[1] == counts[100]
