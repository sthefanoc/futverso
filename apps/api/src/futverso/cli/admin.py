"""Admin CLI: import and validate rulesets, map clubs, add adjustments, seed demo data.

Usage::

    python -m futverso.cli.admin import-rules FILE --actor HANDLE [--dry-run]
    python -m futverso.cli.admin validate-rules [FILE] [--season COMPETITION/LABEL]
    python -m futverso.cli.admin map-club --source SLUG --external-id ID --club SLUG \\
        --actor HANDLE [--confirm] [--note TEXT] [--dry-run]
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
code, duration). Exit codes: 0 success, 1 rejected (a domain rule, an unknown reference,
a structure issue), 2 bad usage (argparse's message on stderr, no JSON), 3 environment
(database unreachable, seed refused).

Writes go through the domain services, so a run is audited where the data model records
it (``dataset_release.created_by``, ``external_mapping.proposed_by``). ``--dry-run`` runs
the same writes inside a transaction that is rolled back after every deferred constraint
has been checked: nothing is kept.
"""

import argparse
import asyncio
import json
import logging
import re
import sys
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy import text
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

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
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service as provenance_service
from futverso.modules.provenance.models import MappingEntity
from futverso.seed.demo import DEFAULT_ACTOR, SeedRefusedError, seed_demo

PROG = "python -m futverso.cli.admin"
EXIT_OK, EXIT_REJECTED, EXIT_USAGE, EXIT_ENVIRONMENT = 0, 1, 2, 3
_ACTOR = re.compile(r"^[a-z][a-z0-9._:-]{0,79}$")  # dataset_release.created_by
_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_SEASON = re.compile(
    r"^(?P<competition>[a-z0-9]+(?:-[a-z0-9]+)*)/(?P<label>[0-9A-Za-z][0-9A-Za-z.-]*)$"
)

audit_logger = logging.getLogger("futverso.cli.admin")


class CommandError(Exception):
    """A rejection found by the CLI itself (an unknown slug, structure issues)."""

    def __init__(
        self, code: str, detail: str, exit_code: int = EXIT_REJECTED, **extra: object
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.exit_code = exit_code
        self.extra = extra


def _pattern(regex: re.Pattern[str], what: str) -> Callable[[str], str]:
    def parse(raw: str) -> str:
        if not regex.fullmatch(raw):
            msg = f"not a valid {what}"
            raise argparse.ArgumentTypeError(msg)
        return raw

    return parse


def _uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        msg = "not a valid UUID"
        raise argparse.ArgumentTypeError(msg) from None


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
    actor = _pattern(_ACTOR, "actor handle (lowercase, e.g. cli:alice)")

    def writer(
        name: str, help_text: str, *, actor_required: bool = True
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text, description=help_text)
        sub.add_argument("--dry-run", action="store_true", help="validate and roll back")
        if actor_required:
            sub.add_argument("--actor", type=actor, required=True, help="who runs the command")
        else:
            sub.add_argument("--actor", type=actor, default=DEFAULT_ACTOR, help="who runs it")
        return sub

    sub = writer("import-rules", "Validate a ruleset file and store it (idempotent).")
    sub.add_argument("file", type=Path)

    sub = commands.add_parser(
        "validate-rules",
        help="Validate a ruleset file and/or a stored season's structure (read-only).",
    )
    sub.add_argument("file", type=Path, nargs="?")
    sub.add_argument(
        "--season", type=_pattern(_SEASON, "COMPETITION/LABEL"), help="COMPETITION/LABEL"
    )

    sub = writer("map-club", "Propose (and optionally confirm) a source's club id mapping.")
    sub.add_argument("--source", type=_pattern(_SLUG, "slug"), required=True)
    sub.add_argument("--external-id", required=True)
    sub.add_argument("--club", type=_pattern(_SLUG, "slug"), required=True)
    sub.add_argument("--confirm", action="store_true", help="also confirm, reviewed by --actor")
    sub.add_argument("--note")

    sub = writer("add-adjustment", "Publish a point adjustment, amendment or revocation.")
    target = sub.add_mutually_exclusive_group()
    target.add_argument("--amends", type=_uuid, metavar="ID", help="adjustment to replace")
    target.add_argument("--revokes", type=_uuid, metavar="ID", help="adjustment to withdraw")
    sub.add_argument("--competition", type=_pattern(_SLUG, "slug"))
    sub.add_argument("--season", help="season label")
    sub.add_argument("--stage", type=_pattern(_SLUG, "slug"))
    sub.add_argument("--club", type=_pattern(_SLUG, "slug"))
    sub.add_argument("--round", type=int, metavar="SEQUENCE", help="effective round")
    sub.add_argument("--points", type=_points)
    sub.add_argument("--reason", required=True)
    sub.add_argument("--effective-on", type=_date, required=True)
    sub.add_argument("--decision-uri")
    sub.add_argument("--slot", type=_pattern(_SLUG, "slot"))

    writer(
        "seed-demo", "Load the fictional demo dataset (local and test only).", actor_required=False
    )
    return parser


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "validate-rules" and args.file is None and args.season is None:
        parser.error("validate-rules needs FILE, --season or both")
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

type Handler = Callable[[argparse.Namespace, AsyncSession, Settings], Awaitable[dict[str, Any]]]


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
    match = _SEASON.fullmatch(season)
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


async def _map_club(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    source = await provenance.source_by_slug(session, args.source)
    if source is None:
        raise CommandError("UNKNOWN_SOURCE", "The source does not exist.")
    clubs = await catalog.club_ids_by_slug(session, [args.club])
    if args.club not in clubs:
        raise CommandError("UNKNOWN_CLUB", "The club does not exist.")
    mapping = await provenance_service.propose_mapping(
        session,
        source_id=source.id,
        entity_type=MappingEntity.CLUB,
        external_id=args.external_id,
        canonical_id=clubs[args.club],
        proposed_by=args.actor,
        note=args.note,
    )
    if args.confirm:
        mapping = await provenance_service.confirm_mapping(
            session, mapping_id=mapping.id, reviewed_by=args.actor
        )
    return {
        "mapping_id": str(mapping.id),
        "status": mapping.status,
        "club_id": str(clubs[args.club]),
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
    "map-club": _map_club,
    "add-adjustment": _add_adjustment,
    "seed-demo": _seed_demo,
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
    settings = settings_factory()
    if args.command == "seed-demo" and settings.APP_ENV not in {"local", "test"}:
        raise SeedRefusedError("The demo seed runs only in the local and test environments.")
    engine = engine_factory(settings)
    try:
        async with admin_session(engine, dry_run=args.dry_run) as session:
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
    exit_code = EXIT_OK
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
    if exit_code != EXIT_OK:
        output["ok"] = False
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
