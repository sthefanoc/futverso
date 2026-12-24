"""Admin CLI commands for ingestion and external mappings (ADR-021, ADR-023).

``ingest sync`` stages a fictional CSV feed and reconciles it; ``ingest reconcile``
re-runs the reconciliation (after a mapping was confirmed, say); ``ingest approve``
publishes the reconciled records as one dataset release (ADR-024; preview it with
``--dry-run``, pin it with ``--expect-plan``); ``ingest report`` prints
the scope's latest run, counts, open issues and the keys still to map; ``ingest
resolve-issue`` records an operator's decision on one issue. ``map-*`` propose (and with
``--confirm`` confirm) a mapping of a source's reference to a canonical entity, and
``review-mapping`` confirms or rejects a proposed one.

A feed file is read only from inside the allowed directory (``INGEST_FILES_DIR``, by
default the packaged fictional feeds): the path is resolved (symlinks included) before
the check, and it is never printed. Output carries identifiers only (external ids,
mapping keys, codes), never source values.
"""

import argparse
import re
import uuid
from pathlib import Path
from typing import Any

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
from futverso.core.config import Settings
from futverso.modules.catalog import public as catalog
from futverso.modules.coverage.service import season_coverage
from futverso.modules.ingestion import public as ingestion_public
from futverso.modules.ingestion import publish, queries
from futverso.modules.ingestion import reconcile as reconciliation
from futverso.modules.ingestion import service as ingestion
from futverso.modules.ingestion.errors import IngestionSourceError
from futverso.modules.ingestion.models import IssueResolution, RunStatus
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.models import MappingEntity, MappingStatus

DEFAULT_FEED_DIR = Path(__file__).resolve().parents[1] / "seed" / "ingestion"
MAX_REPORT_ISSUES = 500
_FILE_NOT_ALLOWED = "The file is not an allowed ingestion feed."
_CODE = pattern(re.compile(r"^[A-Z][A-Z0-9_]{0,39}$"), "issue code")
_PLAN = pattern(re.compile(r"^[0-9a-f]{64}$"), "plan checksum")
_SEASON_REF = pattern(re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,110}$"), "season reference")


def feed_root(settings: Settings) -> Path:
    return settings.INGEST_FILES_DIR or DEFAULT_FEED_DIR


def resolve_feed(raw: str, root: Path) -> Path:
    """The feed file ``raw`` names, if it is a ``.csv`` file inside ``root``.

    Relative paths are relative to ``root``, never to the working directory. Symlinks and
    ``..`` are resolved first, so neither can leave ``root``. Any failure is the same
    fixed error: which check failed, and the path, are never reported.
    """
    resolved: Path | None = None
    try:
        base = root.resolve(strict=True)
        candidate = Path(raw)
        found = (candidate if candidate.is_absolute() else base / candidate).resolve(strict=True)
        if found.is_relative_to(base) and found.is_file() and found.suffix == ".csv":
            resolved = found
    except (OSError, RuntimeError, ValueError):
        resolved = None
    if resolved is None:
        raise CommandError("FILE_NOT_ALLOWED", _FILE_NOT_ALLOWED)
    return resolved


def add_commands(commands: Any, writer: Any) -> None:
    """Registers ``ingest``, the ``map-*`` commands and ``review-mapping``."""
    ingest = commands.add_parser("ingest", help="Stage, reconcile and inspect a source feed.")
    group = ingest.add_subparsers(dest="ingest_command", required=True, metavar="COMMAND")

    def scoped(name: str, help_text: str, *, write: bool = True) -> argparse.ArgumentParser:
        sub = writer(group, name, help_text) if write else group.add_parser(name, help=help_text)
        sub.add_argument("--source", type=slug, required=True)
        sub.add_argument("--season-ref", type=_SEASON_REF, required=True, help="source season")
        return sub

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
    feed = resolve_feed(args.file, feed_root(settings))
    source_id = await _source_id(session, args.source)
    provider = SyntheticCsvProvider(feed, source_slug=args.source)
    try:
        run = await ingestion.sync(
            session, provider=provider, source_id=source_id, season_ref=args.season_ref,
            actor=args.actor, resume_run_id=args.resume_run_id, max_pages=args.max_pages,
        )  # fmt: skip
    except IngestionSourceError as exc:
        latest = await queries.latest_run(
            session, source_id, ingestion.season_scope(args.season_ref)
        )
        raise CommandError(
            exc.code, exc.detail, provider_code=exc.provider_code, run=_run(latest)
        ) from None
    report = None
    if run.status == RunStatus.SUCCEEDED:
        report = await reconciliation.reconcile(
            session, source_id=source_id, season_ref=args.season_ref, actor=args.actor
        )
    return {"run": run.as_dict(), "reconciliation": None if report is None else report.as_dict()}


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
