"""Admin CLI: import and validate rulesets, map clubs, add adjustments, seed demo data.

Usage::

    python -m futverso.cli.admin import-rules FILE --actor HANDLE [--dry-run]
    python -m futverso.cli.admin validate-rules [FILE] [--season COMPETITION/LABEL]
    python -m futverso.cli.admin map-club --source SLUG --external-id ID --club SLUG \\
        --actor HANDLE [--confirm] [--note TEXT] [--dry-run]
    python -m futverso.cli.admin map-season|map-stage|map-round|map-venue|map-match \\
        --source SLUG --external-id KEY TARGET... --actor HANDLE [--confirm] [--dry-run]
    python -m futverso.cli.admin review-mapping ID --decision confirm|reject --actor HANDLE
    python -m futverso.cli.admin ingest sync FILE --source SLUG --season-ref REF \\
        --actor HANDLE [--resume-run-id ID] [--max-pages N] [--dry-run]
    python -m futverso.cli.admin ingest backfill --source SLUG (--http | --file FEED) \\
        (--competition-ref REF | --season-ref REF...) --actor HANDLE [--limit N] \\
        [--max-pages N] [--resume] [--dry-run]
    python -m futverso.cli.admin ingest backfill --source openfootball-football-json \\
        --http --pin SHA40 (--competition-ref br.1 | --season-ref 2025/br.1) \\
        --actor HANDLE [--resume]
    python -m futverso.cli.admin ingest reconcile --source SLUG --season-ref REF --actor HANDLE
    python -m futverso.cli.admin ingest approve --source SLUG --season-ref REF --actor HANDLE \\
        [--run-id ID] [--expect-plan CHECKSUM] [--limit N] [--dry-run]
    python -m futverso.cli.admin ingest report --source SLUG --season-ref REF [--limit N]
    python -m futverso.cli.admin ingest resolve-issue ID --resolution resolved|ignored \\
        --note TEXT --actor HANDLE [--dry-run]
    python -m futverso.cli.admin coverage show --season COMPETITION/LABEL
    python -m futverso.cli.admin coverage certify --season COMPETITION/LABEL \\
        --expect-report CHECKSUM --note TEXT --actor HANDLE [--dry-run]
    python -m futverso.cli.admin coverage revoke --season COMPETITION/LABEL --note TEXT \\
        --actor HANDLE [--dry-run]
    python -m futverso.cli.admin source register --slug SLUG --name TEXT \\
        --kind api|dataset|official|manual [--homepage-url URL] [--terms-url URL] \\
        [--attribution TEXT] [--raw-retention-days N] --actor HANDLE [--dry-run]
    python -m futverso.cli.admin source review --source SLUG \\
        --status approved|rejected|pending [--uses all|storage,display,...] \\
        [--terms-url URL] [--attribution TEXT] [--raw-retention-days N] --note TEXT \\
        --reviewed-on YYYY-MM-DD --actor HANDLE [--dry-run]
    python -m futverso.cli.admin source purge --source SLUG --before ISO-DATETIME \\
        [--raw] [--staged] --actor HANDLE [--dry-run]
    python -m futverso.cli.admin source takedown|reinstate --source SLUG \\
        [--season COMPETITION/LABEL] --reason TEXT [--effective-at ISO-DATETIME] \\
        --actor HANDLE [--dry-run]
    python -m futverso.cli.admin source show --source SLUG
    python -m futverso.cli.admin add-adjustment --competition SLUG --season LABEL \\
        --stage SLUG --club SLUG --points N --reason TEXT --effective-on DATE \\
        --actor HANDLE [--round SEQUENCE] [--decision-uri URI] [--slot SLOT] [--dry-run]
    python -m futverso.cli.admin add-adjustment --amends ID --points N --reason TEXT \\
        --effective-on DATE --actor HANDLE [--dry-run]
    python -m futverso.cli.admin add-adjustment --revokes ID --reason TEXT \\
        --effective-on DATE --actor HANDLE [--dry-run]
    python -m futverso.cli.admin seed-demo [--actor HANDLE] [--dry-run]

Every parsed run prints one JSON object on stdout (``ok``, ``command``, ``dry_run`` and
``result`` or ``error``) and one JSON audit line on stderr (command, actor, outcome, exit
code, duration, and the error type of a failure). Exit codes: 0 success, 1 rejected (a
domain rule, an unknown reference, a structure issue, a file outside the allowed feed
directory), 2 bad usage (argparse's message on stderr, no JSON), 3 environment (database
unreachable, invalid settings, seed refused, or an unexpected error: ``INTERNAL_ERROR``,
never a traceback or an exception message).

Writes go through the domain services, so a run is audited where the data model records
it (``dataset_release.created_by``, ``external_mapping.proposed_by``). ``--dry-run`` runs
the same writes inside a transaction that is rolled back after every deferred constraint
has been checked: nothing is kept.
"""

import argparse
import asyncio
import json
import logging
import sys
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, TextIO

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from futverso.cli import coverage, ingest, source
from futverso.cli.common import (
    EXIT_ENVIRONMENT,
    EXIT_OK,
    EXIT_REJECTED,
    EXIT_USAGE,
    SEASON,
    SLUG,
    CommandError,
    Handler,
    actor,
    parse_uuid,
    pattern,
    season,
    slug,
)
from futverso.cli.rules_file import RulesFile, RulesFileError, load_rules_file
from futverso.core.config import Settings, get_settings
from futverso.core.db import create_engine_from_settings
from futverso.core.errors import AppError, ValidationErrorItem
from futverso.core.logging import JsonFormatter
from futverso.modules.catalog import public as catalog
from futverso.modules.catalog import service as catalog_service
from futverso.modules.catalog.errors import InvalidRulesetError
from futverso.modules.catalog.rules import ruleset_checksum
from futverso.modules.matches.models import ReleaseCause
from futverso.modules.matches.service import (
    AdjustmentAmendment,
    AdjustmentChange,
    AdjustmentRevocation,
    NewAdjustment,
    publish_release,
)
from futverso.seed.demo import DEFAULT_ACTOR, SeedRefusedError, seed_demo

PROG = "python -m futverso.cli.admin"
__all__ = ["EXIT_ENVIRONMENT", "EXIT_OK", "EXIT_REJECTED", "EXIT_USAGE", "CommandError"]

audit_logger = logging.getLogger("futverso.cli.admin")


def _date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        msg = "not an ISO date (YYYY-MM-DD)"
        raise argparse.ArgumentTypeError(msg) from None


def _points(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        msg = "not an integer"
        raise argparse.ArgumentTypeError(msg) from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PROG, description="Futverso admin commands.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def writer(
        group: Any, name: str, help_text: str, *, actor_required: bool = True
    ) -> argparse.ArgumentParser:
        sub: argparse.ArgumentParser = group.add_parser(name, help=help_text, description=help_text)
        sub.add_argument("--dry-run", action="store_true", help="validate and roll back")
        if actor_required:
            sub.add_argument("--actor", type=actor, required=True, help="who runs the command")
        else:
            sub.add_argument("--actor", type=actor, default=DEFAULT_ACTOR, help="who runs it")
        return sub

    sub = writer(commands, "import-rules", "Validate a ruleset file and store it (idempotent).")
    sub.add_argument("file", type=Path)

    sub = commands.add_parser(
        "validate-rules",
        help="Validate a ruleset file and/or a stored season's structure (read-only).",
    )
    sub.add_argument("file", type=Path, nargs="?")
    sub.add_argument("--season", type=season, help="COMPETITION/LABEL")

    ingest.add_club_command(commands, writer)
    sub = writer(commands, "add-adjustment", "Publish a point adjustment, amendment or revocation.")
    target = sub.add_mutually_exclusive_group()
    target.add_argument("--amends", type=parse_uuid, metavar="ID", help="adjustment to replace")
    target.add_argument("--revokes", type=parse_uuid, metavar="ID", help="adjustment to withdraw")
    sub.add_argument("--competition", type=slug)
    sub.add_argument("--season", help="season label")
    sub.add_argument("--stage", type=slug)
    sub.add_argument("--club", type=slug)
    sub.add_argument("--round", type=int, metavar="SEQUENCE", help="effective round")
    sub.add_argument("--points", type=_points)
    sub.add_argument("--reason", required=True)
    sub.add_argument("--effective-on", type=_date, required=True)
    sub.add_argument("--decision-uri")
    sub.add_argument("--slot", type=pattern(SLUG, "slot"))

    writer(
        commands, "seed-demo", "Load the fictional demo dataset (local and test only).",
        actor_required=False,
    )  # fmt: skip
    ingest.add_commands(commands, writer)
    coverage.add_commands(commands, writer)
    source.add_commands(commands, writer)
    return parser


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "ingest":
        args.command = f"ingest {args.ingest_command}"
    if args.command == "coverage":
        args.command = f"coverage {args.coverage_command}"
    if args.command == "source":
        args.command = f"source {args.source_command}"
    if args.command == "validate-rules" and args.file is None and args.season is None:
        parser.error("validate-rules needs FILE, --season or both")
    if args.command == "ingest backfill":
        if args.competition_ref is None and not args.season_ref:
            parser.error("ingest backfill needs --competition-ref, --season-ref or both")
        if len(args.season_ref) > ingest.MAX_SEASON_REFS:
            parser.error("ingest backfill takes at most 100 --season-ref")
        if len(set(args.season_ref)) != len(args.season_ref):
            parser.error("ingest backfill takes each --season-ref once")
        if args.source in ingest.REAL_SOURCES and args.pin is None:
            parser.error("ingest backfill of a real source needs --pin SHA40")
    if args.command == "add-adjustment":
        new = args.amends is None and args.revokes is None
        scope = (args.competition, args.season, args.stage, args.club)
        if new and (None in scope or args.points is None):
            parser.error(
                "a new adjustment needs --competition, --season, --stage, --club and --points"
            )
        if not new and (any(item is not None for item in scope) or args.round or args.slot):
            parser.error("--amends/--revokes take no scope, --round or --slot")
        if args.revokes is not None and args.points is not None:
            parser.error("--revokes takes no --points")
        if args.amends is not None and args.points is None:
            parser.error("--amends needs --points")
    return args


# Sessions: a dedicated connection, so the seed's session-level advisory lock and the
# dry-run's outer transaction live on one connection.


@asynccontextmanager
async def admin_session(engine: AsyncEngine, *, dry_run: bool) -> AsyncGenerator[AsyncSession]:
    """A session whose services commit for real, or into savepoints that are discarded.

    For a dry run the services' commits release savepoints of one outer transaction; at
    the end ``SET CONSTRAINTS ALL IMMEDIATE`` runs the deferred checks (the match
    projection, the ruleset links) before the outer transaction is rolled back.
    """
    async with engine.connect() as connection:
        if not dry_run:
            async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                yield session
            return
        await connection.begin()
        try:
            async with AsyncSession(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                yield session
            await connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        finally:
            await connection.rollback()


# Commands. Each returns the ``result`` object of the JSON output.


def _rules(path: Path) -> RulesFile:
    return load_rules_file(path)


async def _competition_id(session: AsyncSession, slug: str) -> uuid.UUID:
    found = await catalog.competition_id_by_slug(session, slug)
    if found is None:
        raise CommandError("UNKNOWN_COMPETITION", "The competition does not exist.")
    return found


async def _import_rules(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    rules = _rules(args.file)
    competition_id = await _competition_id(session, rules.competition)
    existing = await catalog.ruleset_id_by_version(session, competition_id, rules.version)
    ruleset = await catalog_service.register_ruleset(
        session,
        competition_id=competition_id,
        version=rules.version,
        config=rules.raw_config,
        regulation_uri=rules.regulation_uri,
        effective_from=rules.effective_from,
    )
    return {
        "ruleset_id": str(ruleset.id),
        "competition": rules.competition,
        "version": rules.version,
        "checksum": ruleset.checksum,
        "created": existing is None,
    }


async def _validate_season(session: AsyncSession, season: str) -> dict[str, Any]:
    match = SEASON.fullmatch(season)
    if match is None:  # pragma: no cover - checked by argparse
        raise CommandError("INVALID_SEASON", "The season must be COMPETITION/LABEL.")
    competition_id = await _competition_id(session, match["competition"])
    season_id = await catalog.season_id_by_label(session, competition_id, match["label"])
    if season_id is None:
        raise CommandError("UNKNOWN_SEASON", "The season does not exist.")
    issues = await catalog_service.check_season_structure(session, season_id)
    return {
        "season_id": str(season_id),
        "issues": [
            {"code": issue.code, "stage": issue.stage_slug, "detail": issue.detail}
            for issue in issues
        ],
    }


def _validate_file(path: Path) -> dict[str, Any]:
    rules = _rules(path)
    return {
        "competition": rules.competition,
        "version": rules.version,
        "checksum": ruleset_checksum(rules.config),
    }


async def _new_adjustment(session: AsyncSession, args: argparse.Namespace) -> NewAdjustment:
    competition_id = await _competition_id(session, args.competition)
    season_id = await catalog.season_id_by_label(session, competition_id, args.season)
    if season_id is None:
        raise CommandError("UNKNOWN_SEASON", "The season does not exist.")
    stage_id = (await catalog.stage_ids_by_slug(session, season_id)).get(args.stage)
    if stage_id is None:
        raise CommandError("UNKNOWN_STAGE", "The stage does not exist in the season.")
    club_id = (await catalog.club_ids_by_slug(session, [args.club])).get(args.club)
    participation_id = (
        None
        if club_id is None
        else (await catalog.participation_ids_by_club(session, season_id)).get(club_id)
    )
    if participation_id is None:
        raise CommandError("UNKNOWN_PARTICIPATION", "The club does not take part in the season.")
    round_id = None
    if args.round is not None:
        round_id = (await catalog.round_ids_by_sequence(session, stage_id)).get(args.round)
        if round_id is None:
            raise CommandError("UNKNOWN_ROUND", "The round does not exist in the stage.")
    return NewAdjustment(
        stage_id=stage_id,
        participation_id=participation_id,
        points=args.points,
        reason=args.reason,
        effective_on=args.effective_on,
        effective_round_id=round_id,
        decision_uri=args.decision_uri,
        slot=args.slot,
    )


async def _add_adjustment(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    change: AdjustmentChange
    if args.amends is not None:
        change = AdjustmentAmendment(
            supersedes_id=args.amends, points=args.points, reason=args.reason,
            effective_on=args.effective_on, decision_uri=args.decision_uri,
        )  # fmt: skip
    elif args.revokes is not None:
        change = AdjustmentRevocation(
            supersedes_id=args.revokes, reason=args.reason, effective_on=args.effective_on,
            decision_uri=args.decision_uri,
        )  # fmt: skip
    else:
        change = await _new_adjustment(session, args)
    result = await publish_release(
        session, cause=ReleaseCause.MANUAL, created_by=args.actor, adjustments=[change]
    )
    return {
        "dataset_version": None if result.release is None else result.release.version,
        "adjustment_ids": [str(item) for item in result.adjustment_ids],
        "no_op": result.release is None,
    }


async def _seed_demo(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    return (await seed_demo(session, app_env=settings.APP_ENV, actor=args.actor)).as_dict()


HANDLERS: dict[str, Handler] = {
    "import-rules": _import_rules,
    "add-adjustment": _add_adjustment,
    "seed-demo": _seed_demo,
    **ingest.HANDLERS,
    **coverage.HANDLERS,
    **source.HANDLERS,
}


def _error(code: str, detail: str, errors: Sequence[ValidationErrorItem] = ()) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "detail": detail}
    if errors:
        body["errors"] = [item.model_dump() for item in errors]
    return body


async def _dispatch(
    args: argparse.Namespace,
    settings_factory: Callable[[], Settings],
    engine_factory: Callable[[Settings], AsyncEngine],
) -> dict[str, Any]:
    if args.command == "validate-rules":
        result: dict[str, Any] = {}
        if args.file is not None:
            result["file"] = _validate_file(args.file)
        if args.season is not None:
            settings = settings_factory()
            engine = engine_factory(settings)
            try:
                async with admin_session(engine, dry_run=True) as session:
                    result["season"] = await _validate_season(session, args.season)
            finally:
                await engine.dispose()
            if result["season"]["issues"]:
                raise CommandError(
                    "STRUCTURE_ISSUES", "The season's structure has issues.", result=result
                )
        return result
    try:
        settings = settings_factory()
    except ValidationError:
        # The message may quote DATABASE_URL, so neither it nor the fields are printed.
        raise CommandError(
            "SETTINGS_INVALID", "The settings are invalid.", exit_code=EXIT_ENVIRONMENT
        ) from None
    if args.command == "seed-demo" and settings.APP_ENV not in {"local", "test"}:
        raise SeedRefusedError("The demo seed runs only in the local and test environments.")
    if args.command == "ingest sync":  # before any connection: a refused path costs nothing
        ingest.resolve_feed(args.file, ingest.feed_root(settings))
    if args.command == "ingest backfill":  # likewise a refused feed or a missing HTTP setup
        ingest.check_backfill_feed(args, settings)
    read_only = args.command in ingest.READ_ONLY | coverage.READ_ONLY | source.READ_ONLY
    engine = engine_factory(settings)
    try:
        async with admin_session(engine, dry_run=read_only or args.dry_run) as session:
            return await HANDLERS[args.command](args, session, settings)
    finally:
        await engine.dispose()


async def run(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    settings_factory: Callable[[], Settings] = get_settings,
    engine_factory: Callable[[Settings], AsyncEngine] = create_engine_from_settings,
) -> int:
    """Run a parsed command, print its JSON result and return the exit code."""
    output: dict[str, Any] = {
        "ok": True,
        "command": args.command,
        "dry_run": bool(getattr(args, "dry_run", False)),
    }
    exit_code, error_type = EXIT_OK, None
    try:
        output["result"] = await _dispatch(args, settings_factory, engine_factory)
    except CommandError as exc:
        exit_code = exc.exit_code
        output["error"] = _error(exc.code, exc.detail)
        output.update(exc.extra)
    except (RulesFileError, InvalidRulesetError) as exc:
        exit_code = EXIT_REJECTED
        code = "INVALID_RULES_FILE" if isinstance(exc, RulesFileError) else exc.code
        output["error"] = _error(code, exc.detail, exc.errors)
    except AppError as exc:
        exit_code = EXIT_REJECTED
        output["error"] = _error(exc.code, exc.detail)
    except SeedRefusedError as exc:
        exit_code = EXIT_ENVIRONMENT
        output["error"] = _error("SEED_REFUSED", exc.detail)
    except (IntegrityError, DataError) as exc:
        # A constraint the services do not map (or a deferred one in a dry run): rejected
        # data, not an unavailable database. The type only: messages may quote input.
        exit_code = EXIT_REJECTED
        output["error"] = _error(
            "CONSTRAINT_VIOLATION", f"Database constraint ({type(exc).__name__})."
        )
    except (OperationalError, DBAPIError, OSError) as exc:
        # The type only: driver messages may hold the database URL or input values.
        exit_code = EXIT_ENVIRONMENT
        output["error"] = _error("DATABASE_UNAVAILABLE", f"Database error ({type(exc).__name__}).")
    except Exception as exc:  # the last resort: no traceback, no message
        exit_code, error_type = EXIT_ENVIRONMENT, type(exc).__name__
        output["error"] = _error("INTERNAL_ERROR", "An unexpected error occurred.")
    if exit_code != EXIT_OK:
        output["ok"] = False
        args.error_type = error_type or output["error"]["code"]
    print(json.dumps(output, ensure_ascii=False, sort_keys=True), file=stdout)
    return exit_code


def _audit(stderr: TextIO, args: argparse.Namespace | None, exit_code: int, started: float) -> None:
    handler = logging.StreamHandler(stderr)
    handler.setFormatter(JsonFormatter())
    audit_logger.addHandler(handler)
    audit_logger.propagate = False
    audit_logger.setLevel(logging.INFO)
    try:
        audit_logger.info(
            "admin command",
            extra={
                "command": None if args is None else args.command,
                "actor": None if args is None else getattr(args, "actor", None),
                "dry_run": None if args is None else bool(getattr(args, "dry_run", False)),
                "outcome": "ok" if exit_code == EXIT_OK else "failed",
                "exit_code": exit_code,
                "error_type": None if args is None else getattr(args, "error_type", None),
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
    finally:
        audit_logger.removeHandler(handler)


def main(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    settings_factory: Callable[[], Settings] = get_settings,
    engine_factory: Callable[[Settings], AsyncEngine] = create_engine_from_settings,
) -> int:
    """Parse ``argv``, run the command and return the process exit code."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    started = time.perf_counter()
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        code = EXIT_OK if exc.code == 0 else EXIT_USAGE
        if code != EXIT_OK:
            _audit(err, None, code, started)
        return code
    exit_code = asyncio.run(
        run(args, stdout=out, settings_factory=settings_factory, engine_factory=engine_factory)
    )
    _audit(err, args, exit_code, started)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
