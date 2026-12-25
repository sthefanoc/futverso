"""Publication of reconciled records: ``ingest approve`` (03.4a, ADR-024). Fictional data.

Interruptions are injected by replacing a service function for one call (no sleeps): the
commits before it stay, and a second approval must finish the work as if nothing failed.
"""

import uuid
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from futverso.core.events import OutboxEvent
from futverso.modules.ingestion import publish
from futverso.modules.ingestion.errors import (
    PlanStaleError,
    RunNotInScopeError,
    SourceNotEnabledError,
    UnknownReferenceError,
)
from futverso.modules.ingestion.models import StagingReconciliation, StagingRecord
from futverso.modules.matches.models import DatasetRelease, Match, MatchRevision, ReleaseCause
from futverso.modules.matches.service import MatchUpdate, publish_release, revision_state
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.errors import MappingConflictError, SourceUsageNotPermittedError
from futverso.modules.provenance.errors import UnknownReferenceError as UnknownCanonicalError
from futverso.modules.provenance.models import (
    ExternalMapping,
    LicenceStatus,
    MappingEntity,
    MappingStatus,
)
from tests.integration.ingestion.builders import (
    ACTOR,
    CONFLICTS,
    NOW,
    UPDATE,
    World,
    approve,
    csv_provider,
    feed_source,
    make_world,
    map_refs,
    reconcile,
    states,
    sync,
)

R07_M1 = "ext-match-2033-r07-m1"


class CrashError(Exception):
    """The process died here."""


async def _ready(session: AsyncSession) -> tuple[uuid.UUID, World]:
    """A synced, mapped and reconciled feed: 30 ``new`` verdicts."""
    source_id = (await feed_source(session)).id
    await sync(session, source_id)
    world = await make_world(session)
    await map_refs(session, source_id, world.keys())
    assert (await reconcile(session, source_id)).outcomes["new"] == 30
    return source_id, world


async def _count(session: AsyncSession, model: Any, *where: Any) -> int:
    await session.rollback()
    return await session.scalar(select(func.count()).select_from(model).where(*where)) or 0


async def _totals(session: AsyncSession) -> dict[str, int]:
    match_mappings = ExternalMapping.entity_type == MappingEntity.MATCH
    return {
        "releases": await _count(session, DatasetRelease),
        "matches": await _count(session, Match),
        "revisions": await _count(session, MatchRevision),
        "linked": await _count(session, MatchRevision, MatchRevision.source_record_id.isnot(None)),
        "events": await _count(session, OutboxEvent),
        "match_mappings": await _count(session, ExternalMapping, match_mappings),
        "other_mappings": await _count(session, ExternalMapping, ~match_mappings),
        "published": await _count(session, StagingRecord, StagingRecord.published_version == 1),
    }


async def test_approve_publishes_the_season_once(session: AsyncSession) -> None:
    source_id, world = await _ready(session)
    events_before = await _count(session, OutboxEvent)
    mappings_before = (await _totals(session))["other_mappings"]

    report = await approve(session, source_id)
    assert report.release == {"dataset_version": 1, "revisions_written": 30, "matches_created": 30}
    assert (report.plan["new"], report.plan["changed"]) == (30, 0)
    assert (report.mappings_confirmed, report.records_published, report.recovered) == (30, 30, 0)
    assert len(report.plan_checksum) == 64
    assert not report.no_op
    assert report.seasons == [{"season_id": str(world.season_id), "structure_issues": []}]
    totals = await _totals(session)
    assert totals == {
        "releases": 1, "matches": 30, "revisions": 30, "linked": 30,
        "events": events_before + 1, "match_mappings": 30,
        "other_mappings": mappings_before, "published": 30,
    }  # fmt: skip
    release = await session.get(DatasetRelease, 1)
    assert release is not None
    assert (release.cause, release.created_by) == ("ingestion", ACTOR)
    assert release.note == "ingest approve futverso-synthetic-feed season:2033"
    mappings = (
        await session.scalars(
            select(ExternalMapping).where(ExternalMapping.entity_type == MappingEntity.MATCH)
        )
    ).all()
    assert {(m.status, m.proposed_by, m.reviewed_by, m.note) for m in mappings} == {
        (MappingStatus.CONFIRMED, ACTOR, ACTOR, publish.MAPPING_NOTE)
    }
    assert all(m.source_record_id is not None for m in mappings)

    again = await approve(session, source_id)  # nothing to do: nothing is written
    assert (again.no_op, again.plan["new"], again.skipped["published"]) == (True, 0, 30)
    assert await _totals(session) == totals
    assert (await reconcile(session, source_id)).skipped_published == 30


async def test_a_source_update_publishes_only_what_changed(session: AsyncSession) -> None:
    source_id, _ = await _ready(session)
    await approve(session, source_id)
    match_id = await session.scalar(
        select(ExternalMapping.canonical_id).where(ExternalMapping.external_id == R07_M1)
    )
    await sync(session, source_id, csv_provider(UPDATE))
    assert (await reconcile(session, source_id)).outcomes["changed"] == 3

    report = await approve(session, source_id)
    assert report.release == {"dataset_version": 2, "revisions_written": 3, "matches_created": 0}
    assert (report.plan["changed"], report.mappings_confirmed, report.records_published) == (
        3,
        0,
        3,
    )
    assert report.skipped["published"] == 27
    await session.rollback()
    match = await session.get(Match, match_id)
    assert match is not None
    assert match.current_version == 2
    revision = await session.get(MatchRevision, match.current_revision_id)
    assert revision is not None
    assert revision_state(revision).scheduled_at is not None
    assert await _count(session, Match) == 30
    assert await _count(session, StagingRecord, StagingRecord.published_version == 2) == 3
    assert await states(session) == {"published": 33}


@pytest.mark.parametrize("point", ["after_release", "after_mappings"])
async def test_an_interrupted_approval_is_finished_by_the_next_one(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    source_id, _ = await _ready(session)

    async def die(*args: Any, **kwargs: Any) -> Any:
        raise CrashError

    target = (
        (provenance_service, "confirm_ingested_match_mappings")
        if point == "after_release"
        else (publish, "_mark_published")
    )
    with monkeypatch.context() as patch:
        patch.setattr(*target, die)
        with pytest.raises(CrashError):
            await approve(session, source_id)
    await session.rollback()
    interrupted = await _totals(session)
    assert (interrupted["releases"], interrupted["matches"], interrupted["published"]) == (1, 30, 0)
    assert interrupted["match_mappings"] == (0 if point == "after_release" else 30)
    assert await states(session) == {"reconciled": 30}

    report = await approve(session, source_id)
    assert (report.release, report.records_published, report.recovered) == (None, 30, 30)
    assert report.mappings_confirmed == (30 if point == "after_release" else 0)
    totals = await _totals(session)
    assert (totals["releases"], totals["matches"], totals["revisions"]) == (1, 30, 30)
    assert (totals["match_mappings"], totals["published"]) == (30, 30)
    assert (await approve(session, source_id)).no_op


async def test_a_stale_reconciliation_refuses_the_whole_batch(session: AsyncSession) -> None:
    source_id, _ = await _ready(session)
    await approve(session, source_id)
    await sync(session, source_id, csv_provider(UPDATE))  # staged, not reconciled yet

    with pytest.raises(PlanStaleError):
        await approve(session, source_id)
    assert await _count(session, DatasetRelease) == 1
    assert await states(session) == {"published": 30, "reconciled": 3}  # refreshed
    report = await approve(session, source_id)  # the refreshed plan publishes
    assert (report.plan["changed"], report.records_published) == (3, 3)


async def test_a_pinned_plan_publishes_only_that_plan(session: AsyncSession) -> None:
    source_id, _ = await _ready(session)
    with pytest.raises(PlanStaleError, match="expected"):
        await approve(session, source_id, expect_plan="0" * 64)
    assert await _count(session, DatasetRelease) == 0
    assert await states(session) == {"reconciled": 30}
    preview = await _dry_run(session, source_id)
    report = await approve(session, source_id, expect_plan=preview)
    assert (report.plan_checksum, report.records_published) == (preview, 30)


async def _dry_run(session: AsyncSession, source_id: uuid.UUID) -> str:
    """The plan checksum, as ``--dry-run`` prints it (the CLI test covers the rollback)."""
    items = await publish._items(  # pyright: ignore[reportPrivateUsage]
        session, source_id, "season:2033", None, publish.Context(source_id, NOW),
        publish.ApproveReport("season:2033"),
    )  # fmt: skip
    return publish.plan_checksum([i for i in items if i.verdict.outcome in {"new", "changed"}])


async def test_a_concurrent_writer_makes_the_plan_stale(
    session: AsyncSession,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An editor publishes ``r07-m1`` between the derivation and the release."""
    source_id, _ = await _ready(session)
    await approve(session, source_id)
    await sync(session, source_id, csv_provider(UPDATE))
    await reconcile(session, source_id)
    match_id = await session.scalar(
        select(ExternalMapping.canonical_id).where(ExternalMapping.external_id == R07_M1)
    )
    assert match_id is not None
    real = publish.provenance.records_acquired_at

    async def editor_first(inner: AsyncSession, ids: Any) -> Any:
        async with sessions() as editor:
            match = await editor.get(Match, match_id)
            assert match is not None
            revision = await editor.get(MatchRevision, match.current_revision_id)
            assert revision is not None
            state = replace(revision_state(revision), note="Partida adiada.")
            await publish_release(
                editor, cause=ReleaseCause.MANUAL, created_by="editor:test",
                changes=[MatchUpdate(match_id, match.current_version, state, NOW)],
            )  # fmt: skip
        return await real(inner, ids)

    monkeypatch.setattr(publish.provenance, "records_acquired_at", editor_first)
    with pytest.raises(PlanStaleError):
        await approve(session, source_id)
    monkeypatch.undo()
    assert await _count(session, DatasetRelease) == 2  # the approval and the edit only
    stored = await session.scalar(
        select(StagingReconciliation.expected_version)
        .join(StagingRecord)
        .where(StagingRecord.external_id == R07_M1, StagingRecord.validation_state == "reconciled")
    )
    assert stored == 2  # reconciled again against the edited match


async def test_a_run_and_a_source_must_belong_to_the_scope(session: AsyncSession) -> None:
    source_id, _ = await _ready(session)
    other = await sync(session, source_id, season_ref="2034")
    with pytest.raises(RunNotInScopeError):
        await approve(session, source_id, run_id=other.run_id)
    with pytest.raises(RunNotInScopeError):
        await approve(session, source_id, run_id=uuid.uuid4())
    with pytest.raises(UnknownReferenceError):
        await approve(session, uuid.uuid4())
    report = await approve(session, source_id, run_id=(await _first_run(session)))
    assert report.records_published == 30


async def test_a_real_source_outside_the_registry_is_not_published(session: AsyncSession) -> None:
    source = await feed_source(session, synthetic=False)
    with pytest.raises(SourceNotEnabledError):
        await approve(session, source.id)


async def test_a_mapping_to_another_match_is_a_conflict(session: AsyncSession) -> None:
    """A key mapped to another match stops the mappings commit (all or nothing)."""
    source_id, _ = await _ready(session)
    await approve(session, source_id)
    await session.rollback()
    rows = (
        await session.execute(
            select(ExternalMapping.external_id, ExternalMapping.canonical_id,
                   ExternalMapping.source_record_id)
            .where(ExternalMapping.entity_type == MappingEntity.MATCH)
            .order_by(ExternalMapping.external_id)
        )
    ).all()  # fmt: skip
    (key, first, record), (_, second, _) = rows[0], rows[1]
    assert record is not None
    item = provenance_service.IngestedMatchMapping

    async def confirm(*items: provenance_service.IngestedMatchMapping) -> int:
        return await provenance_service.confirm_ingested_match_mappings(
            session, source_id=source_id, items=items, actor=ACTOR, note="Nota.", now=NOW
        )

    with pytest.raises(MappingConflictError):
        await confirm(item(key, second, record))
    with pytest.raises(UnknownCanonicalError):
        await confirm(item("ext-match-nova", uuid.uuid4(), record))
    assert await confirm(item(key, first, record)) == 0  # already confirmed: left as it is


async def test_records_not_ready_are_counted_and_left_alone(session: AsyncSession) -> None:
    source_id, _ = await _ready(session)
    first_run = await _first_run(session)
    await approve(session, source_id)
    await sync(session, source_id, csv_provider(UPDATE))  # three changes
    await sync(session, source_id, csv_provider(CONFLICTS))  # four results the source contests
    await reconcile(session, source_id)

    pinned = await approve(session, source_id, run_id=first_run)  # the other runs wait
    assert (pinned.no_op, pinned.skipped["other_run"]) == (True, 7)
    report = await approve(session, source_id)
    assert (report.plan["changed"], report.skipped["quarantined"]) == (3, 4)
    assert report.as_dict()["plan"]["unchanged"] == 0
    assert await states(session) == {"published": 33, "quarantined": 4}


async def test_records_of_an_unfinished_run_wait(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    await sync(session, source_id, csv_provider(page_size=10), max_pages=1)  # failed run
    report = await approve(session, source_id)
    assert (report.no_op, report.skipped["pending_run"], report.seasons) == (True, 10, [])


async def test_a_proposed_match_mapping_is_confirmed_and_a_rejected_source_refused(
    session: AsyncSession,
) -> None:
    source_id, _ = await _ready(session)
    await approve(session, source_id)
    await session.rollback()
    match_id, record_id = (
        await session.execute(select(MatchRevision.match_id, MatchRevision.source_record_id))
    ).first() or (None, None)
    assert match_id is not None
    assert record_id is not None
    proposed = await provenance_service.propose_mapping(
        session, source_id=source_id, entity_type=MappingEntity.MATCH,
        external_id="ext-match-extra", canonical_id=match_id, proposed_by="editor:test",
    )  # fmt: skip
    item = provenance_service.IngestedMatchMapping("ext-match-extra", match_id, record_id)
    confirmed = await provenance_service.confirm_ingested_match_mappings(
        session, source_id=source_id, items=[item], actor=ACTOR, note="Nota.", now=NOW
    )
    assert confirmed == 1
    await session.refresh(proposed)
    assert (proposed.status, proposed.proposed_by, proposed.reviewed_by) == (
        MappingStatus.CONFIRMED, "editor:test", ACTOR,
    )  # fmt: skip

    other = await feed_source(session, synthetic=False, slug="fonte-recusada")
    await provenance_service.review_source_terms(
        session, source_id=other.id, status=LicenceStatus.REJECTED, reviewed_by="legal:test",
        reviewed_on=NOW.date(),
    )  # fmt: skip
    with pytest.raises(SourceUsageNotPermittedError):
        await provenance_service.confirm_ingested_match_mappings(
            session, source_id=other.id, items=[item], actor=ACTOR, note="Nota."
        )


async def _first_run(session: AsyncSession) -> uuid.UUID:
    await session.rollback()
    run_id = await session.scalar(
        select(StagingRecord.run_id).order_by(StagingRecord.staged_seq).limit(1)
    )
    assert run_id is not None
    return run_id
