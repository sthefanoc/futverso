"""``GET /seasons/{id}/coverage`` and ``GET /sources`` (task 03.5b, ADR-026, ADR-016).

Fictional data only.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.config import Settings
from futverso.main import create_app
from futverso.modules.coverage import certification
from futverso.modules.coverage.service import season_coverage
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import LicenceStatus, Source, SourceKind
from futverso.modules.provenance.service import SourceUses
from tests.integration.coverage.test_coverage_service import _seasons  # pyright: ignore[reportPrivateUsage]

PRIVATE = ("report_checksum", "ingestion", "actor", "note", "scopes", "licence_note", "terms")


@pytest.fixture
async def client(migrated_database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(migrated_database_url))
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http,
    ):
        yield http


async def test_the_coverage_of_a_season(session: AsyncSession, client: httpx.AsyncClient) -> None:
    seasons = await _seasons(session)
    response = await client.get(f"/api/v1/seasons/{seasons['2033']}/coverage")
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert (data["status"], data["ready_for_certification"]) == ("partial", False)
    assert data["season"]["label"] == "2033"
    assert data["features"]["fixtures"] == {
        "expected_count": 380,
        "observed_count": 0,
        "status": "incomplete",
    }
    assert data["certification"] == {"state": "none", "data_version": None, "recorded_at": None}
    assert body["meta"]["dataset_version"] == 12
    assert body["meta"]["generated_at"].endswith("Z")
    assert not any(key in response.text for key in PRIVATE)

    missing = await client.get(f"/api/v1/seasons/{uuid.uuid4()}/coverage")
    assert (missing.status_code, missing.json()["code"]) == (404, "NOT_FOUND")
    invalid = await client.get("/api/v1/seasons/not-a-uuid/coverage")
    assert invalid.status_code == 422


async def test_a_certified_season_reads_complete(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    seasons = await _seasons(session)
    pinned = (await season_coverage(session, seasons["2031"])).checksum()
    await certification.certify(
        session, seasons["2031"], expected_checksum=pinned, note="Checked", actor="cli:ops"
    )
    data = (await client.get(f"/api/v1/seasons/{seasons['2031']}/coverage")).json()["data"]
    assert (data["status"], data["reasons"]) == ("complete", [])
    assert data["certification"]["state"] == "certified"
    assert data["certification"]["data_version"] == data["data_version"] == 6
    assert data["sources"] == [
        {
            "source": "futverso-demo",
            "licence_state": "approved",
            "fixtures_observed": 380,
            "scores_observed": 380,
            "last_published_at": data["sources"][0]["last_published_at"],
        }
    ]
    assert not any(key in str(data) for key in PRIVATE)


async def test_sources_not_approved_for_display_are_hidden(
    session: AsyncSession, client: httpx.AsyncClient
) -> None:
    seasons = await _seasons(session)
    source = await session.scalar(select(Source).where(Source.slug == "futverso-demo"))
    assert source is not None
    await provenance.review_source_terms(
        session, source_id=source.id, status=LicenceStatus.REJECTED, reviewed_by="cli:ops",
        reviewed_on=date(2031, 12, 1),
    )  # fmt: skip
    data = (await client.get(f"/api/v1/seasons/{seasons['2031']}/coverage")).json()["data"]
    assert data["status"] == "blocked"
    assert data["sources"] == []
    assert data["reasons"][0] == {
        "code": "SOURCE_NOT_APPROVED",
        "severity": "blocking",
        "stage": None,
        "count": 1,
    }
    assert (await client.get("/api/v1/sources")).json()["items"] == []


async def test_the_sources_list(session: AsyncSession, client: httpx.AsyncClient) -> None:
    await _seasons(session)
    for slug, uses in (
        ("fonte-b", SourceUses(display=True)),
        ("fonte-a", SourceUses(storage=True, display=True)),
        ("fonte-oculta", SourceUses(storage=True)),
    ):
        await provenance.register_source(
            session, slug=slug, name=f"Fonte {slug}", kind=SourceKind.MANUAL, is_synthetic=True,
            homepage_url="https://fonte.example/", synthetic_uses=uses,
        )  # fmt: skip

    first = (await client.get("/api/v1/sources", params={"limit": 2})).json()
    assert [item["slug"] for item in first["items"]] == ["fonte-a", "fonte-b"]
    assert first["meta"] == {"limit": 2}
    assert set(first["items"][0]) == {
        "id", "slug", "name", "kind", "homepage_url", "attribution", "is_synthetic",
    }  # fmt: skip
    second = (
        await client.get("/api/v1/sources", params={"limit": 2, "cursor": first["next_cursor"]})
    ).json()
    assert ([item["slug"] for item in second["items"]], second["next_cursor"]) == (
        ["futverso-demo"],
        None,
    )

    for params in ({"limit": 0}, {"limit": 101}, {"unknown": "x"}):
        assert (await client.get("/api/v1/sources", params=params)).status_code == 422
    bad = await client.get("/api/v1/sources", params={"cursor": "not-a-cursor"})
    assert (bad.status_code, bad.json()["code"]) == (400, "INVALID_CURSOR")
