"""The ingestion run service on PostgreSQL, with fictional CSV fixtures only (03.1)."""

import json
import time
import uuid
from datetime import date, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion.contract import (
    Page,
    ProviderMatchDTO,
    ProviderUnavailableError,
    StagedItem,
)
from futverso.modules.ingestion.errors import (
    IngestionConflictError,
    IngestionSourceError,
    IngestionValidationError,
    ProviderSourceMismatchError,
    RunNotResumableError,
    SourceNotEnabledError,
    UnknownReferenceError,
)
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    RunStatus,
    StagingRecord,
    ValidationState,
)
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import LicenceStatus, SourceKind, SourceRecord
from futverso.modules.provenance.service import SourceUses
from tests.integration.ingestion.builders import (
    ACTOR,
    DUPLICATES,
    INVALID,
    NOW,
    UPDATE,
    FailingProvider,
    counts,
    csv_provider,
    feed_source,
    sync,
)


async def _staged(session: AsyncSession) -> set[tuple[str, str]]:
    await session.rollback()
    rows = await session.execute(select(StagingRecord.external_id, StagingRecord.checksum))
    return {(external_id, checksum) for external_id, checksum in rows}


async def test_first_import_records_and_stages_every_row(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    started = time.perf_counter()
    report = await sync(session, source_id)
    elapsed = time.perf_counter() - started
    print(f"\n30-row sync: {elapsed * 1000:.0f} ms")  # recorded in the PR
    assert (report.status, report.records_seen, report.records_staged) == (
        RunStatus.SUCCEEDED,
        30,
        30,
    )
    assert (report.records_unchanged, report.records_rejected, report.pages_done) == (0, 0, 1)
    assert await counts(session) == {"runs": 1, "staged": 30, "issues": 0, "records": 30}
    records = list(await session.scalars(select(SourceRecord)))
    assert {r.record_type for r in records} == {"match"}
    assert all(
        r.payload is not None and r.checksum == provenance.payload_checksum(r.payload)
        for r in records
    )
    for staged in await session.scalars(select(StagingRecord)):
        assert staged.normalized_payload is not None
        match = ProviderMatchDTO.model_validate(staged.normalized_payload)
        assert staged.checksum == provenance.payload_checksum(match.model_dump(mode="json"))
        assert staged.validation_state == ValidationState.STAGED
    assert report.as_dict()["status"] == "succeeded"


async def test_an_identical_reimport_writes_nothing(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    await sync(session, source_id)
    before = await counts(session)
    report = await sync(session, source_id, csv_provider(page_size=7))
    assert (report.records_seen, report.records_staged, report.records_unchanged) == (30, 0, 30)
    assert report.pages_done == 5
    assert await counts(session) == {**before, "runs": 2}


async def test_an_update_stages_only_the_changed_rows(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    await sync(session, source_id)
    report = await sync(session, source_id, csv_provider(UPDATE))
    assert (report.records_staged, report.records_unchanged) == (3, 27)
    assert await counts(session) == {"runs": 2, "staged": 33, "issues": 0, "records": 33}
    # back to the first file: compared with the latest staged record, so restaged;
    # the raw observations already exist (provenance deduplicates by checksum)
    again = await sync(session, source_id)
    assert (again.records_staged, again.records_unchanged) == (3, 27)
    assert await counts(session) == {"runs": 3, "staged": 36, "issues": 0, "records": 33}


async def test_invalid_rows_become_issues_without_their_values(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    report = await sync(session, source_id, csv_provider(INVALID))
    # line 9 belongs to season 2034: skipped, not counted
    assert (report.records_seen, report.records_staged, report.records_rejected) == (7, 1, 6)
    issues = list(await session.scalars(select(IngestionIssue)))
    assert {i.code for i in issues} == {"INVALID_RECORD"}
    assert {i.record_ref for i in issues} == {f"line:{n}" for n in range(3, 9)}
    run = await session.scalar(select(IngestionRun))
    stored = json.dumps(
        [[i.record_ref, i.details, i.code] for i in issues]
        + [[run.cursor if run else None, run.error_code if run else None]]
    )
    for raw in ("BOGUS", "-7", "2033-01-31", "ext-club-05", "bad-"):
        assert raw not in stored


async def test_duplicates_in_a_file(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    report = await sync(session, source_id, csv_provider(DUPLICATES))
    assert (report.records_staged, report.records_unchanged, report.records_rejected) == (2, 1, 1)
    issue = await session.scalar(select(IngestionIssue))
    assert issue is not None
    assert (issue.code, issue.record_ref) == ("CONFLICTING_DUPLICATE", "ext-match-2033-r01-m2")
    blocked = await session.get(StagingRecord, issue.staging_record_id)
    assert blocked is not None
    assert blocked.validation_state == ValidationState.BLOCKED
    # a blocked record is restaged by the next clean import, never counted as unchanged
    clean = await sync(session, source_id)
    assert (clean.records_staged, clean.records_unchanged) == (29, 1)


async def test_a_failed_run_resumes_to_the_same_staged_set(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    one_shot = await sync(session, source_id, csv_provider(page_size=6))
    expected = await _staged(session)
    await session.execute(
        text("TRUNCATE ingestion_issue, staging_reconciliation, staging_record, ingestion_run")
    )
    await session.commit()

    failing = FailingProvider(csv_provider(page_size=6), 2, ProviderUnavailableError("down"))
    with pytest.raises(IngestionSourceError) as caught:
        await sync(session, source_id, failing)
    assert caught.value.provider_code == "SOURCE_UNAVAILABLE"
    failed = await session.scalar(select(IngestionRun))
    assert failed is not None
    assert (failed.status, failed.error_code, failed.pages_done) == (
        "failed",
        "SOURCE_UNAVAILABLE",
        1,
    )
    assert failed.cursor is not None
    assert failed.cursor.endswith(":6")

    resumed = await sync(session, source_id, csv_provider(page_size=6), resume_run_id=failed.id)
    assert resumed.run_id == failed.id
    assert (resumed.status, resumed.pages_done, resumed.records_staged) == (
        RunStatus.SUCCEEDED,
        5,
        one_shot.records_staged,
    )
    assert await _staged(session) == expected
    with pytest.raises(RunNotResumableError):
        await sync(session, source_id, resume_run_id=failed.id)
    with pytest.raises(RunNotResumableError):
        await sync(session, source_id, resume_run_id=uuid.uuid4())


async def test_a_changed_file_cannot_resume(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    paused = await sync(session, source_id, csv_provider(page_size=10), max_pages=1)
    assert (paused.status, paused.error_code, paused.has_cursor) == (
        RunStatus.FAILED,
        "PAGE_LIMIT_REACHED",
        True,
    )
    with pytest.raises(IngestionSourceError) as caught:
        await sync(session, source_id, csv_provider(UPDATE, 10), resume_run_id=paused.run_id)
    assert caught.value.provider_code == "INVALID_CURSOR"
    assert (await counts(session))["staged"] == 10


async def test_a_stale_running_run_is_interrupted_then_resumable(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    stale = IngestionRun(source_id=source_id, scope="season:2033", created_by=ACTOR, started_at=NOW)
    session.add(stale)
    await session.commit()  # its process died: the row says running, the lock is free
    report = await sync(session, source_id, resume_run_id=stale.id)
    assert (report.run_id, report.status, report.records_staged) == (stale.id, "succeeded", 30)
    other = IngestionRun(source_id=source_id, scope="season:2033", created_by=ACTOR, started_at=NOW)
    session.add(other)
    await session.commit()
    await sync(session, source_id)
    await session.refresh(other)
    assert (other.status, other.error_code) == ("failed", "INTERRUPTED")


async def test_refusals_write_nothing(session: AsyncSession) -> None:
    feed = await feed_source(session, uses=None)
    pending = feed.id
    cases: list[tuple[uuid.UUID, SyntheticCsvProvider, type[Exception]]] = [
        (uuid.uuid4(), csv_provider(), UnknownReferenceError),
        (pending, csv_provider(), SourceUsageNotPermittedError),
        (
            pending,
            SyntheticCsvProvider(INVALID, source_slug="outro"),
            ProviderSourceMismatchError,
        ),
    ]
    for source_id, provider, error in cases:
        with pytest.raises(error):
            await sync(session, source_id, provider)
    with pytest.raises(IngestionValidationError):
        await sync(session, pending, season_ref="bad season")
    with pytest.raises(IngestionValidationError):
        await sync(session, pending, max_pages=0)
    assert feed.slug == "futverso-synthetic-feed"  # a refusal leaves the caller's objects
    assert await counts(session) == {"runs": 0, "staged": 0, "issues": 0, "records": 0}


async def test_a_real_source_outside_the_registry_is_not_ingested(session: AsyncSession) -> None:
    fictional_real = await provenance_service.register_source(
        session, slug="futverso-synthetic-feed", name="Feed", kind=SourceKind.DATASET,
        homepage_url="https://feed.futverso.example/", terms_url="https://feed.futverso.example/t",
    )  # fmt: skip
    await provenance_service.review_source_terms(
        session, source_id=fictional_real.id, status=LicenceStatus.APPROVED,
        reviewed_by="admin:licencas", reviewed_on=date(2033, 1, 1), uses=SourceUses(storage=True),
    )  # fmt: skip
    with pytest.raises(SourceNotEnabledError):
        await sync(session, fictional_real.id)
    assert await counts(session) == {"runs": 0, "staged": 0, "issues": 0, "records": 0}


async def test_a_source_rejected_during_a_run_stops_it(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id

    class RejectingProvider(FailingProvider):
        async def fetch_matches(
            self, season_ref: str, cursor: str | None, updated_since: datetime | None
        ) -> Page[StagedItem]:
            if cursor is not None:  # between pages: the licence review lands
                await provenance_service.review_source_terms(
                    session, source_id=source_id, status=LicenceStatus.REJECTED,
                    reviewed_by="admin:licencas", reviewed_on=date(2033, 6, 1),
                )  # fmt: skip
            return await self.inner.fetch_matches(season_ref, cursor, updated_since)

    provider = RejectingProvider(csv_provider(page_size=10), 0, ProviderUnavailableError("x"))
    with pytest.raises(SourceUsageNotPermittedError):
        await sync(session, source_id, provider)
    run = await session.scalar(select(IngestionRun))
    assert run is not None
    assert (run.status, run.error_code, run.records_staged) == (
        "failed",
        "SOURCE_USAGE_NOT_PERMITTED",
        10,
    )  # the first page was legal when it was written and stays


async def test_the_issue_cap_fails_the_run(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    with pytest.raises(IngestionConflictError, match="too many issues"):
        await sync(session, source_id, csv_provider(INVALID), max_issues=3)
    run = await session.scalar(select(IngestionRun))
    assert run is not None
    assert (run.status, run.error_code) == ("failed", "TOO_MANY_ISSUES")
    assert (await counts(session))["issues"] == 0


class _BadCursorProvider(FailingProvider):
    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        page = await self.inner.fetch_matches(season_ref, cursor, updated_since)
        if self.fail_on == 1:
            raise RuntimeError("adapter bug")
        return Page(items=page.items, next_cursor="pagina@2")  # a cursor may not hold '@'


@pytest.mark.parametrize(("fail_on", "error", "code"), [
    (0, IngestionValidationError, "INGESTION_VALIDATION_ERROR"),
    (1, RuntimeError, "INTERNAL_ERROR"),
])  # fmt: skip
async def test_unexpected_failures_end_the_run(
    session: AsyncSession, fail_on: int, error: type[Exception], code: str
) -> None:
    source_id = (await feed_source(session)).id
    provider = _BadCursorProvider(csv_provider(), fail_on, ProviderUnavailableError("x"))
    with pytest.raises(error):
        await sync(session, source_id, provider)
    run = await session.scalar(select(IngestionRun))
    assert run is not None
    assert (run.status, run.error_code, run.records_staged) == ("failed", code, 0)
