"""Admin CLI commands for ingestion and external mappings (ADR-021, ADR-023).

``ingest sync`` stages a fictional CSV feed and reconciles it; ``ingest backfill`` does so
for several seasons of a synthetic source, over the fictional HTTP feed (``--http``) or a
CSV feed (``--file``), with ``--resume``, ``--limit`` and ``--max-pages`` (ADR-028), and of
a real source of ``REAL_SOURCES`` over its pinned host only (``--http --pin SHA40``: no
``--file`` and no ``--dry-run``, at most one fetch per scope a day, ADR-031);
``ingest reconcile``
re-runs the reconciliation (after a mapping was confirmed, say); ``ingest approve``
publishes the reconciled records as one dataset release (ADR-024; preview it with
``--dry-run``, pin it with ``--expect-plan``); ``ingest report`` prints
the scope's latest run, counts, open issues, the keys still to map and its latest
scheduled sync jobs (ADR-027); ``ingest
resolve-issue`` records an operator's decision on one issue. ``map-*`` propose (and with
``--confirm`` confirm) a mapping of a source's reference to a canonical entity, and
``review-mapping`` confirms or rejects a proposed one.

A feed file is read only from inside the allowed directory (``INGEST_FILES_DIR``, by
default the packaged fictional feeds): the path is resolved (symlinks included) before
the check, and it is never printed. Output carries identifiers only (external ids,
mapping keys, codes), never source values.
"""

import argparse
import contextlib
import re
import uuid
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli.common import (
    SEASON,
    CommandError,
    Handler,
    parse_uuid,
    pattern,
    positive_int,
    season,
    slug,
)
from futverso.core import jobs
from futverso.core.config import Settings
from futverso.core.logging import quiet_http_loggers
from futverso.modules.catalog import public as catalog
from futverso.modules.coverage.service import season_coverage
from futverso.modules.ingestion import backfill, publish, queries, scheduled
from futverso.modules.ingestion import public as ingestion_public
from futverso.modules.ingestion import reconcile as reconciliation
from futverso.modules.ingestion import service as ingestion
from futverso.modules.ingestion.contract import FootballProvider
from futverso.modules.ingestion.errors import IngestionSourceError
from futverso.modules.ingestion.feeds import DEFAULT_FEED_DIR as DEFAULT_FEED_DIR
from futverso.modules.ingestion.feeds import feed_root as feed_root
from futverso.modules.ingestion.feeds import resolve_feed as resolve_feed
from futverso.modules.ingestion.fictional_http import FictionalHttpProvider
from futverso.modules.ingestion.http_client import (
    HttpFetcher,
    HttpProviderNotConfiguredError,
    http_policy,
)
from futverso.modules.ingestion.models import IssueResolution
from futverso.modules.ingestion.openfootball import (
    OPENFOOTBALL,
    OpenfootballProvider,
    SeasonNotOfferedError,
    offered,
)
from futverso.modules.ingestion.providers import (
    OPENFOOTBALL_SLUG,
    PIN,
    REAL_SOURCES,
    pinned_policy,
)
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.models import MappingEntity, MappingStatus

MAX_REPORT_ISSUES = 500
MAX_SEASON_REFS = backfill.MAX_SEASON_REFS
REPORT_JOBS = 5  # the scope's latest scheduled syncs (job_run, ADR-027)
_CODE = pattern(re.compile(r"^[A-Z][A-Z0-9_]{0,39}$"), "issue code")
_PLAN = pattern(re.compile(r"^[0-9a-f]{64}$"), "plan checksum")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,110}$")
_SEASON_REF = pattern(_REF, "season reference")
_COMPETITION_REF = pattern(_REF, "competition reference")
_PIN = pattern(PIN, "commit pin (40 lowercase hex characters)")


def _no_transport() -> httpx.AsyncBaseTransport | None:
    return None


# The backfill's HTTP transport (``None``: the network). A seam read on each call, so
# tests swap in an ``ASGITransport`` of the fictional feed or a ``MockTransport``.
http_transport: Callable[[], httpx.AsyncBaseTransport | None] = _no_transport


def add_commands(commands: Any, writer: Any) -> None:
    """Registers ``ingest``, the ``map-*`` commands and ``review-mapping``."""
    ingest = commands.add_parser("ingest", help="Stage, reconcile and inspect a source feed.")
    group = ingest.add_subparsers(dest="ingest_command", required=True, metavar="COMMAND")

    def scoped(name: str, help_text: str, *, write: bool = True) -> argparse.ArgumentParser:
        sub = writer(group, name, help_text) if write else group.add_parser(name, help=help_text)
        sub.add_argument("--source", type=slug, required=True)
        sub.add_argument("--season-ref", type=_SEASON_REF, required=True, help="source season")
        return sub

    sub = writer(group, "backfill", "Sync and reconcile the seasons of a source.")
    sub.add_argument("--source", type=slug, required=True)
    feed = sub.add_mutually_exclusive_group(required=True)
    feed.add_argument("--http", action="store_true", help="the INGEST_HTTP_* or pinned feed")
    feed.add_argument("--file", metavar="FEED", help="a .csv file inside INGEST_FILES_DIR")
    sub.add_argument("--competition-ref", type=_COMPETITION_REF, metavar="REF")
    sub.add_argument("--season-ref", type=_SEASON_REF, action="append", default=[], metavar="REF")
    sub.add_argument("--limit", type=positive_int, metavar="N", help="seasons to sync")
    sub.add_argument("--max-pages", type=positive_int, metavar="N", help="pages per season")
    sub.add_argument("--resume", action="store_true", help="skip done seasons, resume failed")
    sub.add_argument("--pin", type=_PIN, metavar="SHA40", help="a real source's commit")
    sub = scoped("sync", "Stage a feed file of a synthetic source, then reconcile it.")
    sub.add_argument("file", help="a .csv file inside INGEST_FILES_DIR")
    sub.add_argument("--resume-run-id", type=parse_uuid, metavar="ID", help="failed run")
    sub.add_argument("--max-pages", type=positive_int, metavar="N")
    scoped("reconcile", "Reconcile the scope's staged records again.")
    sub = scoped("approve", "Publish the scope's reconciled records as one dataset release.")
    sub.add_argument("--run-id", type=parse_uuid, metavar="ID", help="only this run's records")
    sub.add_argument("--expect-plan", type=_PLAN, metavar="CHECKSUM", help="a dry run's checksum")
    sub.add_argument("--limit", type=positive_int, default=50, help="planned records to list")
    sub = scoped(
        "report", "Print the scope's run, counts, open issues and unmapped keys.", write=False
    )
    sub.add_argument("--limit", type=positive_int, default=50, help="issues to list (max 500)")
    sub.add_argument("--code", type=_CODE, help="list only issues with this code")
    sub = writer(group, "resolve-issue", "Resolve (fixed) or ignore (acknowledged) an issue.")
    sub.add_argument("issue_id", type=parse_uuid, metavar="ISSUE_ID")
    sub.add_argument("--resolution", choices=("resolved", "ignored"), required=True)
    sub.add_argument("--note", required=True)

    targets: dict[str, list[tuple[str, Any]]] = {
        "map-season": [("--season", season)],
        "map-stage": [("--season", season), ("--stage", slug)],
        "map-round": [("--season", season), ("--stage", slug), ("--round", positive_int)],
        "map-venue": [("--venue", slug)],
        "map-match": [("--match-id", parse_uuid)],
    }
    for name, options in targets.items():
        sub = writer(commands, name, f"Map a source's {name[4:]} reference (proposed for review).")
        _mapping_options(sub)
        for flag, kind in options:
            sub.add_argument(flag, type=kind, required=True)
    sub = writer(commands, "review-mapping", "Confirm or reject a proposed mapping.")
    sub.add_argument("mapping_id", type=parse_uuid, metavar="MAPPING_ID")
    sub.add_argument("--decision", choices=("confirm", "reject"), required=True)
    sub.add_argument("--note")


def _mapping_options(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--source", type=slug, required=True)
    sub.add_argument("--external-id", required=True, help="the source's reference or key")
    sub.add_argument("--confirm", action="store_true", help="also confirm, reviewed by --actor")
    sub.add_argument("--note")


def add_club_command(commands: Any, writer: Any) -> None:
    sub = writer(commands, "map-club", "Map a source's club reference (proposed for review).")
    _mapping_options(sub)
    sub.add_argument("--club", type=slug, required=True)


# Lookups


async def _source_id(session: AsyncSession, source: str) -> uuid.UUID:
    found = await provenance.source_by_slug(session, source)
    if found is None:
        raise CommandError("UNKNOWN_SOURCE", "The source does not exist.")
    return found.id


async def season_id_for(session: AsyncSession, raw: str) -> uuid.UUID:
    match = SEASON.fullmatch(raw)
    competition_id = (
        None
        if match is None
        else await catalog.competition_id_by_slug(session, match["competition"])
    )
    if match is None or competition_id is None:
        raise CommandError("UNKNOWN_COMPETITION", "The competition does not exist.")
    season_id = await catalog.season_id_by_label(session, competition_id, match["label"])
    if season_id is None:
        raise CommandError("UNKNOWN_SEASON", "The season does not exist.")
    return season_id


async def _stage_id(session: AsyncSession, args: argparse.Namespace) -> uuid.UUID:
    stage_id = (
        await catalog.stage_ids_by_slug(session, await season_id_for(session, args.season))
    ).get(args.stage)
    if stage_id is None:
        raise CommandError("UNKNOWN_STAGE", "The stage does not exist in the season.")
    return stage_id


async def _round_id(session: AsyncSession, args: argparse.Namespace) -> uuid.UUID:
    round_id = (await catalog.round_ids_by_sequence(session, await _stage_id(session, args))).get(
        args.round
    )
    if round_id is None:
        raise CommandError("UNKNOWN_ROUND", "The round does not exist in the stage.")
    return round_id


async def _by_slug(session: AsyncSession, value: str, kind: str) -> uuid.UUID:
    lookup = catalog.club_ids_by_slug if kind == "club" else catalog.venue_ids_by_slug
    found = (await lookup(session, [value])).get(value)
    if found is None:
        raise CommandError(f"UNKNOWN_{kind.upper()}", f"The {kind} does not exist.")
    return found


async def _canonical(session: AsyncSession, args: argparse.Namespace) -> uuid.UUID:
    match args.command:
        case "map-club":
            return await _by_slug(session, args.club, "club")
        case "map-venue":
            return await _by_slug(session, args.venue, "venue")
        case "map-season":
            return await season_id_for(session, args.season)
        case "map-stage":
            return await _stage_id(session, args)
        case "map-round":
            return await _round_id(session, args)
        case _:  # map-match: existence is checked when the mapping is proposed
            match_id: uuid.UUID = args.match_id
            return match_id


# Mappings


async def map_entity(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    """Proposes the mapping (and confirms it with ``--confirm``). Idempotent: the same
    target again returns the existing mapping (confirming a proposed one with
    ``--confirm``); another target for the same key is ``MAPPING_CONFLICT``."""
    del settings
    entity = MappingEntity(args.command.removeprefix("map-"))
    source_id = await _source_id(session, args.source)
    canonical_id = await _canonical(session, args)
    existing = (
        await provenance.active_mappings(session, source_id, entity, [args.external_id])
    ).get(args.external_id)
    if existing is not None and existing.canonical_id != canonical_id:
        raise CommandError("MAPPING_CONFLICT", "The reference is already mapped elsewhere.")
    if existing is not None and existing.mapping_id is not None:
        mapping_id, status, created = existing.mapping_id, existing.status, False
    else:
        mapping = await provenance_service.propose_mapping(
            session, source_id=source_id, entity_type=entity, external_id=args.external_id,
            canonical_id=canonical_id, proposed_by=args.actor, note=args.note,
        )  # fmt: skip
        mapping_id, status, created = mapping.id, MappingStatus(mapping.status), True
    if args.confirm and status == MappingStatus.PROPOSED:
        await provenance_service.confirm_mapping(
            session, mapping_id=mapping_id, reviewed_by=args.actor
        )
        status = MappingStatus.CONFIRMED
    result = {
        "mapping_id": str(mapping_id),
        "entity": entity.value,
        "status": status.value,
        "canonical_id": str(canonical_id),
        "created": created,
    }
    if entity == MappingEntity.CLUB:
        result["club_id"] = str(canonical_id)
    return result


async def _review_mapping(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    review = (
        provenance_service.confirm_mapping
        if args.decision == "confirm"
        else provenance_service.reject_mapping
    )
    mapping = await review(
        session, mapping_id=args.mapping_id, reviewed_by=args.actor, note=args.note
    )
    return {"mapping_id": str(mapping.id), "status": MappingStatus(mapping.status).value}


# Ingestion


async def _ingest_sync(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    try:
        synced = await scheduled.sync_scope(
            session, settings=settings, source=args.source, season_ref=args.season_ref,
            file=args.file, actor=args.actor, resume_run_id=args.resume_run_id,
            max_pages=args.max_pages,
        )  # fmt: skip
    except IngestionSourceError as exc:
        source_id = await _source_id(session, args.source)
        latest = await queries.latest_run(
            session, source_id, ingestion.season_scope(args.season_ref)
        )
        raise CommandError(
            exc.code, exc.detail, provider_code=exc.provider_code, run=_run(latest)
        ) from None
    return synced.as_dict()


def _check_real_source(args: argparse.Namespace) -> None:
    if not args.http:
        raise CommandError("FILE_NOT_ALLOWED", "A real source is fetched over HTTP only.")
    if args.dry_run:  # the request would go out though nothing is kept (decision N9)
        raise CommandError("DRY_RUN_FETCH_REFUSED", "A real source cannot be fetched in a dry run.")
    try:
        if args.competition_ref is not None and args.competition_ref not in OPENFOOTBALL:
            raise SeasonNotOfferedError("The competition is not offered by this source.")
        for season_ref in args.season_ref:
            offered(season_ref)
    except SeasonNotOfferedError as exc:
        raise CommandError(exc.code, exc.detail) from None


def check_backfill_feed(args: argparse.Namespace, settings: Settings) -> None:
    """The backfill's feed, checked before any connection: ``FILE_NOT_ALLOWED``,
    ``HTTP_NOT_CONFIGURED`` (a fixed text, no setting is echoed), and for a real source
    ``PIN_NOT_APPLICABLE``, ``DRY_RUN_FETCH_REFUSED`` or ``SEASON_NOT_OFFERED``."""
    if args.source in REAL_SOURCES:
        _check_real_source(args)
        return
    if args.pin is not None:
        raise CommandError("PIN_NOT_APPLICABLE", "Only a real source takes a commit pin.")
    if not args.http:
        resolve_feed(args.file, feed_root(settings))
        return
    try:
        http_policy(settings)
    except HttpProviderNotConfiguredError as exc:
        raise CommandError(exc.code, exc.detail) from None


def _planned_seasons(args: argparse.Namespace) -> int:
    """The request budget of a real source: one request per planned season (N8)."""
    if args.season_ref:
        return len(args.season_ref)
    return len(OPENFOOTBALL[args.competition_ref].seasons)


async def _ingest_backfill(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    """``ingest backfill`` (ADR-028, ADR-031): the source is checked before any request."""
    source_id = await _source_id(session, args.source)
    real = args.source == OPENFOOTBALL_SLUG
    kind = "openfootball" if real else "http" if args.http else "csv"
    summary: dict[str, Any] = {"provider": kind, "source": args.source}
    if real:
        summary["pin"] = args.pin
    async with contextlib.AsyncExitStack() as stack:
        provider: FootballProvider
        if real:
            quiet_http_loggers()
            policy = pinned_policy(settings, args.source, args.pin, seasons=_planned_seasons(args))
            fetcher = await stack.enter_async_context(
                HttpFetcher(policy, transport=http_transport())
            )
            provider = OpenfootballProvider(fetcher, pin=args.pin)
        elif args.http:
            quiet_http_loggers()
            fetcher = await stack.enter_async_context(  # closed whatever happens next
                HttpFetcher(http_policy(settings), transport=http_transport())
            )
            provider = FictionalHttpProvider(fetcher, source_slug=args.source)
        else:
            feed = resolve_feed(args.file, feed_root(settings))
            provider = SyntheticCsvProvider(feed, source_slug=args.source)
        try:
            report = await backfill.backfill(
                session, provider=provider, source_id=source_id, actor=args.actor,
                competition_ref=args.competition_ref, season_refs=args.season_ref,
                resume=args.resume, limit=args.limit, max_pages=args.max_pages,
            )  # fmt: skip
        except backfill.BackfillFailedError as exc:
            error = exc.error
            failed = None
            if exc.failed_season is not None:
                scope = ingestion.season_scope(exc.failed_season)
                failed = _run(await queries.latest_run(session, source_id, scope))
            source_error = isinstance(error, IngestionSourceError)
            raise CommandError(
                error.code, error.detail, **summary, **exc.report.as_dict(),
                failed_season=exc.failed_season, run=failed,
                provider_code=error.provider_code if source_error else None,
                retryable=error.retryable if source_error else False,
                retry_after_s=error.retry_after_s if source_error else None,
            ) from None  # fmt: skip
    return {**summary, **report.as_dict()}


async def _ingest_reconcile(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    report = await reconciliation.reconcile(
        session,
        source_id=await _source_id(session, args.source),
        season_ref=args.season_ref,
        actor=args.actor,
    )
    return {"reconciliation": report.as_dict()}


async def _ingest_approve(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    report = await publish.approve(
        session, source_id=await _source_id(session, args.source), season_ref=args.season_ref,
        actor=args.actor, run_id=args.run_id, expect_plan=args.expect_plan,
    )  # fmt: skip
    result = report.as_dict(limit=min(args.limit, MAX_REPORT_ISSUES))
    for season_result in result["seasons"]:  # coverage after the release (ADR-026)
        coverage = await season_coverage(session, uuid.UUID(season_result["season_id"]))
        season_result["coverage"] = coverage.summary()
    return result


def _run(run: Any) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "run_id": str(run.id),
        "status": run.status,
        "pages_done": run.pages_done,
        "records_seen": run.records_seen,
        "records_staged": run.records_staged,
        "records_unchanged": run.records_unchanged,
        "records_rejected": run.records_rejected,
        "error_code": run.error_code,
        "created_by": run.created_by,
        "has_cursor": run.cursor is not None,
        "started_at": run.started_at.isoformat(),
        "ended_at": None if run.ended_at is None else run.ended_at.isoformat(),
    }


async def _ingest_report(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    if args.limit > MAX_REPORT_ISSUES:
        raise CommandError("INVALID_LIMIT", "At most 500 issues are listed.")
    source_id = await _source_id(session, args.source)
    scope = ingestion.season_scope(args.season_ref)
    counts = await queries.scope_counts(session, source_id, scope)
    by_code = await queries.open_issues_by_code(session, source_id, scope)
    listed = await queries.open_issues(session, source_id, scope, limit=args.limit, code=args.code)
    seasons = await ingestion_public.seasons_for_scope(session, source_id, args.season_ref)
    return {
        "scope": scope,
        "run": _run(await queries.latest_run(session, source_id, scope)),
        **counts,
        "issues": {
            "open_total": sum(by_code.values()),
            "open_by_code": by_code,
            "unmapped_keys": await queries.unmapped_keys(session, source_id, scope),
            "listed": [
                {
                    "id": str(issue.id),
                    "code": issue.code,
                    "severity": issue.severity,
                    "record_ref": issue.record_ref,
                    "details": issue.details,
                    "run_id": str(issue.run_id),
                    "created_at": issue.created_at.isoformat(),
                }
                for issue in listed
            ],
        },
        "coverage": [
            (await season_coverage(session, season_id)).summary() for season_id in seasons
        ],
        "jobs": [
            {
                "job_id": str(job.id),
                "task_name": job.task_name,
                "status": job.status,
                "attempts": job.attempts,
                "error_code": job.error_code,
                "started_at": job.started_at.isoformat(),
                "ended_at": None if job.ended_at is None else job.ended_at.isoformat(),
            }
            for job in await jobs.recent_for_key(
                session, scheduled.sync_job_key(args.source, args.season_ref), limit=REPORT_JOBS
            )
        ],
    }


async def _resolve_issue(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    issue = await reconciliation.resolve_issue(
        session,
        issue_id=args.issue_id,
        resolution=IssueResolution(args.resolution),
        actor=args.actor,
        note=args.note,
    )
    return {
        "issue_id": str(issue.id),
        "resolution": issue.resolution,
        "resolved_at": None if issue.resolved_at is None else issue.resolved_at.isoformat(),
    }


HANDLERS: dict[str, Handler] = {
    "ingest backfill": _ingest_backfill,
    "ingest sync": _ingest_sync,
    "ingest reconcile": _ingest_reconcile,
    "ingest approve": _ingest_approve,
    "ingest report": _ingest_report,
    "ingest resolve-issue": _resolve_issue,
    "review-mapping": _review_mapping,
    **{
        name: map_entity
        for name in ("map-club", "map-season", "map-stage", "map-round", "map-venue", "map-match")
    },
}
READ_ONLY = frozenset({"ingest report"})
