"""Fictional ingestion builders (03.1). Every URL uses the reserved .example domain."""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion import service
from futverso.modules.ingestion.contract import FootballProvider, Page, ProviderError, StagedItem
from futverso.modules.ingestion.models import IngestionIssue, IngestionRun, StagingRecord
from futverso.modules.ingestion.service import RunReport
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import Source, SourceKind, SourceRecord
from futverso.modules.provenance.service import SourceUses

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ingestion"
LEAGUE = FIXTURES / "synthetic-league-2033.csv"
UPDATE = FIXTURES / "synthetic-league-2033-update.csv"
INVALID = FIXTURES / "synthetic-invalid-rows.csv"
DUPLICATES = FIXTURES / "synthetic-duplicates.csv"
SLUG = "futverso-synthetic-feed"
NOW = datetime(2033, 6, 1, 12, 0, tzinfo=UTC)
ACTOR = "ingestion:test"
STORED = SourceUses(storage=True, display=True)


async def feed_source(
    session: AsyncSession, *, uses: SourceUses | None = STORED, synthetic: bool = True
) -> Source:
    """The fictional feed; ``uses=None`` leaves it pending, ``synthetic=False`` makes it
    a (still fictional) non-synthetic source."""
    return await provenance.register_source(
        session,
        slug=SLUG,
        name="Feed fictício",
        kind=SourceKind.DATASET,
        homepage_url="https://feed.futverso.example/",
        terms_url="https://feed.futverso.example/termos",
        is_synthetic=synthetic,
        synthetic_uses=uses if synthetic else None,
    )


def csv_provider(path: Path = LEAGUE, page_size: int = 200) -> SyntheticCsvProvider:
    return SyntheticCsvProvider(path, source_slug=SLUG, page_size=page_size)


async def sync(
    session: AsyncSession,
    source_id: uuid.UUID,
    provider: FootballProvider | None = None,
    *,
    resume_run_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    max_issues: int = service.MAX_ISSUES,
    season_ref: str = "2033",
) -> RunReport:
    return await service.sync(
        session,
        provider=provider or csv_provider(),
        source_id=source_id,
        season_ref=season_ref,
        actor=ACTOR,
        resume_run_id=resume_run_id,
        max_pages=max_pages,
        max_issues=max_issues,
        now=NOW,
    )


async def counts(session: AsyncSession) -> dict[str, int]:
    await session.rollback()
    tables = {
        "runs": IngestionRun,
        "staged": StagingRecord,
        "issues": IngestionIssue,
        "records": SourceRecord,
    }
    return {
        name: await session.scalar(select(func.count()).select_from(model)) or 0
        for name, model in tables.items()
    }


class FailingProvider:
    """Delegates to ``inner`` and raises ``error`` when asked for page ``fail_on`` (1-based)."""

    def __init__(self, inner: SyntheticCsvProvider, fail_on: int, error: ProviderError) -> None:
        self.inner, self.fail_on, self.error, self.calls = inner, fail_on, error, 0
        self.source_slug = inner.source_slug
        self.capabilities = inner.capabilities
        self.list_competitions = inner.list_competitions
        self.list_seasons = inner.list_seasons

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        self.calls += 1
        if self.calls == self.fail_on:
            raise self.error
        return await self.inner.fetch_matches(season_ref, cursor, updated_since)


class GatedProvider(FailingProvider):
    """Pauses inside its first fetch until ``release`` is set (``entered`` says it is in)."""

    def __init__(self, inner: SyntheticCsvProvider) -> None:
        super().__init__(inner, fail_on=0, error=ProviderError("unused"))
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        self.entered.set()
        await self.release.wait()
        return await super().fetch_matches(season_ref, cursor, updated_since)
