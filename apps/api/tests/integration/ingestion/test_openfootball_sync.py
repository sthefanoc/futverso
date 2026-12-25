"""openfootball against PostgreSQL (ADR-031), over ``httpx.MockTransport`` serving the
recorded fixtures as ``text/plain``. The source row is a test double with ``.example``
URLs; no real host is reachable (pytest-socket). Every clock is injected."""

import uuid
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion import backfill, publish, queries, reconcile, service
from futverso.modules.ingestion.contract import FootballProvider
from futverso.modules.ingestion.errors import (
    IngestionSourceError,
    ProviderSourceMismatchError,
    SourceNotEnabledError,
)
from futverso.modules.ingestion.fictional_http import FictionalHttpProvider
from futverso.modules.ingestion.http_client import HttpFetcher, HttpPolicy
from futverso.modules.ingestion.models import IngestionRun, StagingRecord
from futverso.modules.ingestion.openfootball import PAYLOAD_KEYS, OpenfootballProvider
from futverso.modules.ingestion.providers import OPENFOOTBALL_SLUG, pinned_policy
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import LicenceStatus, SourceKind
from futverso.modules.provenance.service import SourceUses
from tests.conftest import SettingsFactory
from tests.integration.ingestion.builders import (
    ACTOR,
    LEAGUE,
    NOW,
    counts,
    feed_source,
    open_issues,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ingestion" / "openfootball"
EXCERPT = (FIXTURES / "2025-br.1-excerpt.json").read_bytes()
SHAPES = (FIXTURES / "synthetic-shapes.json").read_bytes()
PIN = "d2e7f3a19cc33c927bc094a6206e6251475cfa20"
FILE_URL = f"https://raw.githubusercontent.com/openfootball/football.json/{PIN}/2025/br.1.json"
SEASON = "2025/br.1"
PLAIN = {"Content-Type": "text/plain; charset=utf-8"}


class Served:
    """Serves ``body`` as text/plain (or ``status``) and records every URL asked for."""

    def __init__(self, body: bytes = EXCERPT, status: int = 200) -> None:
        self.body, self.status = body, status
        self.urls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        return httpx.Response(self.status, content=self.body, headers=PLAIN)


async def _no_sleep(seconds: float) -> None:
    raise AssertionError(f"unexpected wait of {seconds} s")


@pytest.fixture
def openfootball(make_settings: SettingsFactory) -> Callable[[Served], OpenfootballProvider]:
    def build(served: Served) -> OpenfootballProvider:
        policy = pinned_policy(make_settings(), OPENFOOTBALL_SLUG, PIN, seasons=1)
        fetcher = HttpFetcher(policy, transport=httpx.MockTransport(served), sleep=_no_sleep)
        return OpenfootballProvider(fetcher, pin=PIN)

    return build


async def real_source(
    session: AsyncSession, status: LicenceStatus | None = LicenceStatus.APPROVED
) -> uuid.UUID:
    """The openfootball slug as a non-synthetic test double (``status=None``: pending)."""
    source = await provenance_service.register_source(
        session, slug=OPENFOOTBALL_SLUG, name="openfootball (test double)",
        kind=SourceKind.DATASET, homepage_url="https://football-json.example/",
        terms_url="https://football-json.example/licence",
    )  # fmt: skip
    if status is not None:
        approved = status == LicenceStatus.APPROVED
        await provenance_service.review_source_terms(
            session, source_id=source.id, status=status, reviewed_by="admin:licencas",
            reviewed_on=date(2026, 12, 25),
            uses=SourceUses(storage=True, display=True) if approved else None,
        )  # fmt: skip
    return source.id


async def sync(
    session: AsyncSession, source_id: uuid.UUID, provider: FootballProvider, **kwargs: Any
) -> service.RunReport:
    return await service.sync(
        session, provider=provider, source_id=source_id, season_ref=SEASON, actor=ACTOR,
        **{"now": NOW, **kwargs},
    )  # fmt: skip


async def scalar(session: AsyncSession, sql: str) -> Any:
    await session.rollback()
    return await session.scalar(text(sql))


async def test_the_excerpt_stages_unresolved_records_once_a_day(
    session: AsyncSession, openfootball: Callable[[Served], OpenfootballProvider]
) -> None:
    source_id = await real_source(session)
    served = Served()
    report = await sync(session, source_id, openfootball(served))
    assert (report.records_staged, report.records_rejected, report.pages_done) == (8, 0, 1)
    assert served.urls == [FILE_URL]
    player = "SELECT count(*) FROM source_record WHERE payload ? 'goals1' OR payload ? 'goals2'"
    assert await scalar(session, player) == 0
    keys = "SELECT DISTINCT jsonb_object_keys(payload) FROM source_record"
    assert set((await session.scalars(text(keys))).all()) == set(PAYLOAD_KEYS)
    uris = "SELECT DISTINCT reference_uri FROM source_record"
    assert list((await session.scalars(text(uris))).all()) == [FILE_URL]

    reconciled = await service_reconcile(session, source_id)
    assert reconciled["outcomes"]["unresolved"] == 8
    keys_left = await unmapped(session, source_id)
    assert {entity: len(found) for entity, found in keys_left.items()} == {
        "club": 16, "season": 1, "stage": 1, "round": 1,
    }  # fmt: skip
    assert "São Paulo FC" in keys_left["club"]
    checksums = select(StagingRecord.checksum).order_by(StagingRecord.checksum)
    before = list((await session.scalars(checksums)).all())

    again = await sync(session, source_id, openfootball(served), now=NOW + timedelta(days=1))
    assert (again.records_staged, again.records_unchanged) == (0, 8)
    await session.rollback()
    assert list((await session.scalars(checksums)).all()) == before
    assert served.urls == [FILE_URL, FILE_URL]


async def service_reconcile(session: AsyncSession, source_id: uuid.UUID) -> dict[str, Any]:
    report = await reconcile.reconcile(
        session, source_id=source_id, season_ref=SEASON, actor=ACTOR, now=NOW
    )
    return report.as_dict()


async def unmapped(session: AsyncSession, source_id: uuid.UUID) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for row in await queries.unmapped_keys(session, source_id, service.season_scope(SEASON)):
        found.setdefault(row["entity"], set()).add(row["key"])
    return found


async def test_the_shapes_keep_no_player_data_and_publish_nothing(
    session: AsyncSession, openfootball: Callable[[Served], OpenfootballProvider]
) -> None:
    source_id = await real_source(session)
    report = await sync(session, source_id, openfootball(Served(SHAPES)))
    assert (report.records_seen, report.records_staged, report.records_rejected) == (12, 6, 6)
    issues = await open_issues(session)
    assert sorted((issue.code, issue.record_ref) for issue in issues if issue.record_ref) == [
        ("CONFLICTING_DUPLICATE", "2025/br.1:Alfa.example EC~Beta.example FC"),
        ("INVALID_RECORD", "item:11"),
        ("INVALID_RECORD", "item:4"),
        ("INVALID_RECORD", "item:5"),
        ("INVALID_RECORD", "item:6"),
        ("INVALID_RECORD", "item:8"),
    ]
    for table, column in (
        ("source_record", "payload"),
        ("staging_record", "normalized_payload"),
        ("ingestion_issue", "details"),
    ):
        leaked = f"SELECT count(*) FROM {table} WHERE {column}::text LIKE '%SENTINELA%'"  # noqa: S608
        assert await scalar(session, leaked) == 0, table
        goals = f"SELECT count(*) FROM {table} WHERE {column}::text LIKE '%goals%'"  # noqa: S608
        assert await scalar(session, goals) == 0, table
    await service_reconcile(session, source_id)
    approved = await publish.approve(  # the synthetic-only guard is lifted (ADR-031)
        session, source_id=source_id, season_ref=SEASON, actor=ACTOR, now=NOW
    )
    assert (approved.no_op, approved.release, approved.records_published) == (True, None, 0)


async def test_a_provider_of_the_other_kind_is_refused_before_any_request(
    session: AsyncSession,
) -> None:
    source_id = await real_source(session)
    served = Served()
    csv = SyntheticCsvProvider(LEAGUE, source_slug=OPENFOOTBALL_SLUG)
    fictional_policy = HttpPolicy(
        base_url=httpx.URL("https://feed.futverso.example/v1"),
        allowed_hosts=frozenset({"feed.futverso.example"}),
    )
    fetcher = HttpFetcher(fictional_policy, transport=httpx.MockTransport(served))
    async with FictionalHttpProvider(fetcher, source_slug=OPENFOOTBALL_SLUG) as fictional:
        for provider in (csv, fictional):
            with pytest.raises(ProviderSourceMismatchError):
                await sync(session, source_id, provider)
    other = await feed_source(session, synthetic=False, slug="fonte-real-ficticia")
    with pytest.raises(SourceNotEnabledError):  # a real source with no REAL_SOURCES entry
        await sync(session, other.id, SyntheticCsvProvider(LEAGUE, source_slug=other.slug))
    assert (served.urls, (await counts(session))["runs"]) == ([], 0)


async def test_a_synthetic_source_never_takes_the_real_provider(
    session: AsyncSession, openfootball: Callable[[Served], OpenfootballProvider]
) -> None:
    synthetic = await feed_source(session, slug=OPENFOOTBALL_SLUG)
    served = Served()
    with pytest.raises(ProviderSourceMismatchError):
        await sync(session, synthetic.id, openfootball(served))
    assert (served.urls, (await counts(session))["runs"]) == ([], 0)


@pytest.mark.parametrize("status", [None, LicenceStatus.REJECTED])
async def test_a_source_not_approved_makes_no_request(
    session: AsyncSession,
    openfootball: Callable[[Served], OpenfootballProvider],
    status: LicenceStatus | None,
) -> None:
    source_id = await real_source(session, status)
    served = Served()
    with pytest.raises(SourceUsageNotPermittedError):
        await sync(session, source_id, openfootball(served))
    assert (served.urls, (await counts(session))["runs"]) == ([], 0)


async def test_any_run_in_the_last_day_blocks_the_fetch(
    session: AsyncSession, openfootball: Callable[[Served], OpenfootballProvider]
) -> None:
    """A failed run counts too (decision N8); the window is exactly 24 hours."""
    source_id = await real_source(session)
    down = Served(status=503)
    with pytest.raises(IngestionSourceError) as failed:
        await sync(session, source_id, openfootball(down))
    assert (failed.value.provider_code, down.urls) == ("SOURCE_UNAVAILABLE", [FILE_URL])

    served = Served()
    for later in (timedelta(hours=1), timedelta(hours=23, minutes=59)):
        with pytest.raises(backfill.BackfillFailedError) as refused:
            await backfill.backfill(
                session, provider=openfootball(served), source_id=source_id, actor=ACTOR,
                season_refs=[SEASON], now=NOW + later,
            )  # fmt: skip
        assert refused.value.error.code == "FETCH_TOO_SOON"
        assert refused.value.report.requests == 0
    assert served.urls == []
    await session.rollback()
    runs = select(IngestionRun.status).order_by(IngestionRun.started_at)
    assert list((await session.scalars(runs)).all()) == ["failed"]

    done = await backfill.backfill(
        session, provider=openfootball(served), source_id=source_id, actor=ACTOR,
        season_refs=[SEASON], now=NOW + timedelta(days=1),
    )  # fmt: skip
    assert (done.requests, done.seasons[0].action, served.urls) == (1, "synced", [FILE_URL])
    await session.rollback()
    assert await session.scalar(select(func.count()).select_from(IngestionRun)) == 2
