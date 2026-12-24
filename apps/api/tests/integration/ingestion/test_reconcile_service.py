"""Reconciliation and quarantine of staged records (03.3a, ADR-023). Fictional data only."""

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion import queries
from futverso.modules.ingestion.contract import IssueCode
from futverso.modules.ingestion.errors import (
    IngestionValidationError,
    IssueAlreadyResolvedError,
    IssueNotFoundError,
)
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IssueResolution,
    RunStatus,
    StagingReconciliation,
)
from futverso.modules.ingestion.reconcile import resolve_issue
from futverso.modules.matches.models import Match
from futverso.modules.provenance.models import MappingEntity
from tests.integration.ingestion.builders import (
    ACTOR,
    CLUBS,
    CONFLICTS,
    DUPLICATES,
    NOW,
    UPDATE,
    World,
    csv_provider,
    feed_source,
    make_world,
    map_refs,
    open_issues,
    publish_new,
    reconcile,
    states,
    sync,
)
from tests.integration.matches.builders import create_match

UNRESOLVED = IssueCode.UNRESOLVED_REFERENCES


async def _source(session: AsyncSession) -> uuid.UUID:
    source_id = (await feed_source(session)).id
    await sync(session, source_id)
    return source_id


async def _mapped(session: AsyncSession) -> tuple[uuid.UUID, World]:
    """A synced feed whose references are all confirmed."""
    source_id = await _source(session)
    world = await make_world(session)
    await map_refs(session, source_id, world.keys())
    return source_id, world


async def test_without_mappings_every_record_is_quarantined_once(session: AsyncSession) -> None:
    source_id = await _source(session)
    report = await reconcile(session, source_id)
    assert report.records == 30
    assert report.outcomes["unresolved"] == 30
    assert (report.issues_opened, report.issues_resolved) == (30, 0)
    assert await states(session) == {"quarantined": 30}
    issues = await open_issues(session, UNRESOLVED)
    assert len(issues) == 30
    first = issues[0].details or {}
    assert {ref["entity"] for ref in first["refs"]} == {"season", "stage", "round", "club", "venue"}
    assert all(ref["mapping"] == "missing" for ref in first["refs"])
    keys = await queries.unmapped_keys(session, source_id, "season:2033")
    by_entity: dict[str, int] = {}
    for row in keys:
        by_entity[row["entity"]] = by_entity.get(row["entity"], 0) + 1
    assert by_entity == {"season": 1, "stage": 1, "round": 10, "club": 6, "venue": 6}
    assert {row["key"] for row in keys if row["entity"] == "round"} == {
        f"liga-ficticia-ingestao/2033/pontos-corridos/r{n:02d}" for n in range(1, 11)
    }

    assert report.as_dict()["outcomes"]["unresolved"] == 30  # what the 03.3b CLI prints
    again = await reconcile(session, source_id)  # nothing changed: nothing is written
    assert (again.issues_opened, again.issues_resolved, again.outcomes["unresolved"]) == (0, 0, 30)
    assert len(await open_issues(session)) == 30
    assert await states(session) == {"quarantined": 30}


async def test_confirmed_mappings_plan_new_matches_and_resolve_the_issues(
    session: AsyncSession,
) -> None:
    source_id = await _source(session)
    await reconcile(session, source_id)
    world = await make_world(session)
    await map_refs(session, source_id, world.keys())

    report = await reconcile(session, source_id)
    assert report.outcomes["new"] == 30
    assert (report.issues_opened, report.issues_resolved) == (0, 30)
    assert await states(session) == {"reconciled": 30}
    assert await open_issues(session) == []
    resolved = (await session.scalars(select(IngestionIssue))).all()
    assert {(i.resolution, i.resolved_by) for i in resolved} == {("resolved", ACTOR)}
    slots = set((await session.scalars(select(StagingReconciliation.planned_slot))).all())
    assert len(slots) == 30
    assert all(slot and slot.startswith("ing-") for slot in slots)

    assert await publish_new(session, source_id, world) == 30  # what 03.4 will do
    assert (await reconcile(session, source_id)).outcomes["unchanged"] == 30

    await sync(session, source_id, csv_provider(UPDATE))  # three rows changed at the source
    report = await reconcile(session, source_id)
    assert (report.outcomes["changed"], report.outcomes["unchanged"]) == (3, 27)
    changed = (
        await session.scalars(
            select(StagingReconciliation).where(StagingReconciliation.outcome == "changed")
        )
    ).all()
    assert {verdict.expected_version for verdict in changed} == {1}
    assert all(verdict.match_id is not None for verdict in changed)


async def test_a_proposed_mapping_never_resolves(session: AsyncSession) -> None:
    source_id = await _source(session)
    await reconcile(session, source_id)
    world = await make_world(session)
    await map_refs(session, source_id, world.keys(), proposed_only=frozenset({CLUBS[0]}))

    report = await reconcile(session, source_id)
    assert (report.outcomes["unresolved"], report.outcomes["new"]) == (10, 20)
    # 20 records resolved; 10 kept a problem with other details: old issue resolved, new one
    assert (report.issues_resolved, report.issues_opened) == (30, 10)
    issues = await open_issues(session, UNRESOLVED)
    assert len(issues) == 10
    for issue in issues:
        [ref] = (issue.details or {})["refs"]
        assert (ref["entity"], ref["key"], ref["mapping"]) == ("club", CLUBS[0], "proposed")
        assert ref["field"] in {"home_ref", "away_ref"}


async def test_published_results_conflict_without_failing_the_run(session: AsyncSession) -> None:
    source_id, world = await _mapped(session)
    await reconcile(session, source_id)
    await publish_new(session, source_id, world)

    run = await sync(session, source_id, csv_provider(CONFLICTS))
    assert (run.status, run.records_staged) == (RunStatus.SUCCEEDED, 4)
    report = await reconcile(session, source_id)  # returns normally
    assert (report.outcomes["conflict"], report.outcomes["unchanged"]) == (4, 26)
    found = {i.record_ref: i.details for i in await open_issues(session)}
    assert found == {
        # awarded 3-0, the source now says played 1-1 (03.2 review finding 1)
        "ext-match-2033-r06-m3": {
            "rule": "status_transition", "current_status": "awarded", "source_status": "finished"
        },
        "ext-match-2033-r05-m1": {
            "rule": "published_result", "current_status": "finished", "source_status": "finished"
        },
        "ext-match-2033-r02-m2": {
            "rule": "status_transition", "current_status": "finished", "source_status": "scheduled"
        },
        "ext-match-2033-r01-m3": {"rule": "INVALID_SCORE"},  # extra time in a league
    }  # fmt: skip
    codes = {i.code for i in await open_issues(session)}
    assert codes == {IssueCode.STATUS_CONFLICT, IssueCode.MATCH_RULE_VIOLATION}


async def test_an_unmapped_existing_match_is_never_attached(session: AsyncSession) -> None:
    source_id, world = await _mapped(session)
    # A match of the same fixture published without a mapping (e.g. by the demo seed).
    await create_match(
        session, world.stage_id, world.participations[CLUBS[0]], world.participations[CLUBS[5]]
    )
    report = await reconcile(session, source_id)
    assert (report.outcomes["new"], report.outcomes["conflict"]) == (29, 1)
    [issue] = await open_issues(session)
    assert (issue.code, issue.record_ref, issue.details) == (
        IssueCode.MATCH_NOT_MAPPED,
        "ext-match-2033-r01-m1",
        {"reason": "natural_key_taken"},
    )
    assert await session.scalar(select(func.count()).select_from(Match)) == 1


async def test_an_unlinked_duplicate_holds_its_record_until_resolved(session: AsyncSession) -> None:
    source_id, _ = await _mapped(session)
    run = await sync(session, source_id, csv_provider(DUPLICATES))
    assert (run.records_unchanged, run.records_rejected) == (3, 1)  # first occurrence unchanged
    [duplicate] = await open_issues(session, IssueCode.CONFLICTING_DUPLICATE)
    assert duplicate.staging_record_id is None  # 03.1 review finding 4

    report = await reconcile(session, source_id)
    assert (report.outcomes["held"], report.outcomes["new"]) == (1, 29)
    assert report.issues_opened == 0

    await resolve_issue(
        session, issue_id=duplicate.id, resolution=IssueResolution.RESOLVED, actor=ACTOR,
        note="The source confirmed the first row.", now=NOW,
    )  # fmt: skip
    report = await reconcile(session, source_id)
    assert (report.outcomes["held"], report.outcomes["new"]) == (0, 30)
    assert await states(session) == {"reconciled": 30}


async def test_sync_stays_idempotent_after_reconciliation(session: AsyncSession) -> None:
    source_id = await _source(session)
    await reconcile(session, source_id)
    again = await sync(session, source_id)
    assert (again.records_staged, again.records_unchanged) == (0, 30)  # F2


async def test_a_newer_record_supersedes_the_issues_of_the_older_one(
    session: AsyncSession,
) -> None:
    source_id = await _source(session)
    await reconcile(session, source_id)
    await sync(session, source_id, csv_provider(UPDATE))  # 3 newer records
    report = await reconcile(session, source_id)
    assert (report.issues_resolved, report.issues_opened) == (3, 3)
    assert len(await open_issues(session)) == 30
    notes = await session.scalars(
        select(IngestionIssue.resolution_note).where(IngestionIssue.resolution == "resolved")
    )
    assert set(notes) == {"Resolved by reconciliation: a newer staged record superseded this one."}


async def test_a_staged_payload_that_no_longer_validates_is_quarantined(
    session: AsyncSession,
) -> None:
    source_id = await _source(session)
    await session.execute(
        text(
            "INSERT INTO staging_record (run_id, source_id, record_type, external_id,"
            " source_record_id, checksum, normalized_payload)"
            " SELECT run_id, source_id, record_type, 'ext-match-broken', source_record_id,"
            " repeat('0', 64), '{}'::jsonb FROM staging_record LIMIT 1"
        )
    )
    await session.commit()
    report = await reconcile(session, source_id)
    assert report.outcomes["conflict"] == 1
    [issue] = await open_issues(session, IssueCode.STAGED_PAYLOAD_INVALID)
    assert (issue.record_ref, issue.details) == ("ext-match-broken", {})


async def test_ignored_issues_stay_ignored_and_resolved_ones_reopen(session: AsyncSession) -> None:
    source_id = await _source(session)
    await reconcile(session, source_id)
    first, second = (await open_issues(session))[:2]
    first_ref, second_ref = first.record_ref, second.record_ref
    first_id, second_id = first.id, second.id
    await resolve_issue(
        session, issue_id=first_id, resolution=IssueResolution.IGNORED, actor=ACTOR,
        note="Known gap in the fictional feed.",
    )  # fmt: skip
    await resolve_issue(
        session, issue_id=second_id, resolution=IssueResolution.RESOLVED, actor=ACTOR,
        note="Mapped, supposedly.",
    )  # fmt: skip
    report = await reconcile(session, source_id)
    assert report.issues_opened == 1  # the resolved problem persists; the ignored one is quiet
    refs = [i.record_ref for i in await open_issues(session)]
    assert first_ref not in refs
    assert second_ref in refs

    with pytest.raises(IssueAlreadyResolvedError):
        await resolve_issue(
            session, issue_id=first_id, resolution=IssueResolution.RESOLVED, actor=ACTOR,
            note="Again.",
        )  # fmt: skip
    with pytest.raises(IssueNotFoundError):
        await resolve_issue(
            session, issue_id=uuid.uuid4(), resolution=IssueResolution.IGNORED, actor=ACTOR,
            note="Unknown.",
        )  # fmt: skip
    for resolution, note in ((IssueResolution.IGNORED, "  "), (IssueResolution.OPEN, "Open.")):
        with pytest.raises(IngestionValidationError):
            await resolve_issue(
                session, issue_id=second_id, resolution=resolution, actor=ACTOR, note=note
            )


async def test_records_of_unfinished_runs_wait_and_an_empty_scope_reports_nothing(
    session: AsyncSession,
) -> None:
    source_id = (await feed_source(session)).id
    await sync(session, source_id, csv_provider(page_size=10), max_pages=1)  # failed run
    report = await reconcile(session, source_id)
    assert (report.records, report.pending_run) == (10, 10)
    empty = await reconcile(session, source_id, page_size=7)  # still pending, paged by 7
    assert empty.pending_run == 10
    with pytest.raises(IngestionValidationError):
        await reconcile(session, source_id, page_size=0)
    assert MappingEntity.MATCH not in {
        row["entity"] for row in await queries.unmapped_keys(session, source_id, "season:2033")
    }


async def test_the_report_queries_describe_the_scope(session: AsyncSession) -> None:
    source_id = await _source(session)
    scope = "season:2033"
    await sync(session, source_id, csv_provider(UPDATE))
    await reconcile(session, source_id)
    run = await queries.latest_run(session, source_id, scope)
    assert run is not None
    assert run.records_staged == 3  # the update run, not the first one
    assert await queries.scope_counts(session, source_id, scope) == {
        "staging": {"quarantined": 30},
        "reconciliation": {"unresolved": 30},
    }
    assert await queries.open_issues_by_code(session, source_id, scope) == {UNRESOLVED: 30}
    page = await queries.open_issues(session, source_id, scope, limit=5, code=UNRESOLVED)
    assert len(page) == 5
    assert await queries.open_issues(session, source_id, "season:2034") == []
