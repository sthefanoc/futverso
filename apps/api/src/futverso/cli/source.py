"""Admin CLI commands for sources: register, licence review, purge and takedown (ADR-030).

- ``source register`` creates a non-synthetic ``pending`` source with every use off
  (synthetic sources stay seed-only);
- ``source review`` records a licence review; the actor is the reviewer;
- ``source purge`` drops raw and/or staged payloads before a time (neither flag: both);
- ``source takedown`` / ``source reinstate`` append a withhold or a reinstate row for the
  source or one season (``--season``);
- ``source show`` prints the review and the withholds in effect (read-only).

The ADR-029 takedown procedure is: ``review --status rejected``, ``purge --raw --staged``,
``takedown``. Outputs never echo payloads.
"""

import argparse
import re
from datetime import date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli.common import CommandError, Handler, season, slug
from futverso.cli.ingest import season_id_for
from futverso.core.config import Settings
from futverso.modules.ingestion.purge import purge_staged_payloads
from futverso.modules.provenance import public as provenance
from futverso.modules.provenance import service
from futverso.modules.provenance.models import (
    USES,
    LicenceStatus,
    Source,
    SourceKind,
    TakedownAction,
)

TEXT_MAX = 500
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
USE_NAMES = tuple(use.removeprefix("allows_") for use in USES)
_ACTIONS = {"takedown": TakedownAction.WITHHOLD, "reinstate": TakedownAction.REINSTATE}


def _text(raw: str) -> str:
    if not raw.strip() or len(raw) > TEXT_MAX:
        msg = f"1 to {TEXT_MAX} characters, not blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _reason(raw: str) -> str:
    """A takedown reason: also no control characters (the table's CHECK refuses them)."""
    if _CONTROL.search(_text(raw)):
        msg = "no control characters"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _instant(raw: str) -> datetime:
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        value = None
    if value is None or value.utcoffset() is None:
        msg = "not an ISO date-time with a time zone"
        raise argparse.ArgumentTypeError(msg)
    return value


def _day(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        msg = "not an ISO date (YYYY-MM-DD)"
        raise argparse.ArgumentTypeError(msg) from None


def _uses(raw: str) -> service.SourceUses:
    names = USE_NAMES if raw == "all" else tuple(raw.split(","))
    if not names or not set(names) <= set(USE_NAMES) or len(set(names)) != len(names):
        msg = f"'all' or a comma-separated list of {', '.join(USE_NAMES)}"
        raise argparse.ArgumentTypeError(msg)
    return service.SourceUses(**dict.fromkeys(names, True))


def _retention(raw: str) -> int:
    if not raw.isdigit():
        msg = "not a non-negative integer"
        raise argparse.ArgumentTypeError(msg)
    return int(raw)


def add_commands(commands: Any, writer: Any) -> None:
    """Registers the ``source`` group."""
    group = commands.add_parser("source", help="Register, review, purge and take down sources.")
    sub_commands = group.add_subparsers(dest="source_command", required=True, metavar="COMMAND")

    sub = writer(sub_commands, "register", "Register a non-synthetic source, pending review.")
    sub.add_argument("--slug", type=slug, required=True)
    sub.add_argument("--name", type=_text, required=True)
    sub.add_argument("--kind", choices=[kind.value for kind in SourceKind], required=True)
    sub.add_argument("--homepage-url")
    sub.add_argument("--terms-url")
    sub.add_argument("--attribution", type=_text)
    sub.add_argument("--raw-retention-days", type=_retention, metavar="N")

    sub = writer(sub_commands, "review", "Record a source's licence review.")
    sub.add_argument("--source", type=slug, required=True)
    sub.add_argument("--status", choices=[status.value for status in LicenceStatus], required=True)
    sub.add_argument("--uses", type=_uses, help="all, or e.g. storage,display")
    sub.add_argument("--terms-url")
    sub.add_argument("--attribution", type=_text)
    sub.add_argument("--raw-retention-days", type=_retention, metavar="N")
    sub.add_argument("--note", type=_text, required=True)
    sub.add_argument("--reviewed-on", type=_day, required=True, metavar="YYYY-MM-DD")

    sub = writer(sub_commands, "purge", "Drop payloads stored before a time (checksums stay).")
    sub.add_argument("--source", type=slug, required=True)
    sub.add_argument("--before", type=_instant, required=True, metavar="ISO-DATETIME")
    sub.add_argument("--raw", action="store_true", help="source_record payloads")
    sub.add_argument("--staged", action="store_true", help="staging_record payloads")

    for name, help_text in (
        ("takedown", "Withhold the results of a source, or of one season of it."),
        ("reinstate", "Lift a takedown of the same scope."),
    ):
        sub = writer(sub_commands, name, help_text)
        sub.add_argument("--source", type=slug, required=True)
        sub.add_argument("--season", type=season, help="COMPETITION/LABEL (default: all)")
        sub.add_argument("--reason", type=_reason, required=True)
        sub.add_argument("--effective-at", type=_instant, metavar="ISO-DATETIME")

    sub = sub_commands.add_parser("show", help="Print a source's review and withholds.")
    sub.add_argument("--source", type=slug, required=True)


async def _source(session: AsyncSession, raw: str) -> provenance.SourceSummary:
    found = await provenance.source_by_slug(session, raw)
    if found is None:
        raise CommandError("UNKNOWN_SOURCE", "The source does not exist.")
    return found


def _review(source: Source) -> dict[str, Any]:
    return {
        "source": source.slug,
        "licence_status": source.licence_status,
        "is_synthetic": source.is_synthetic,
        "uses": [name for name in USE_NAMES if getattr(source, f"allows_{name}")],
        "reviewed_on": None if source.terms_reviewed_on is None else str(source.terms_reviewed_on),
    }


async def _register(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    source = await service.register_source(
        session, slug=args.slug, name=args.name, kind=SourceKind(args.kind),
        homepage_url=args.homepage_url, terms_url=args.terms_url,
        attribution=args.attribution, raw_retention_days=args.raw_retention_days,
    )  # fmt: skip
    return {"source_id": str(source.id), **_review(source)}


async def _review_cmd(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    found = await _source(session, args.source)
    source = await service.review_source_terms(
        session, source_id=found.id, status=LicenceStatus(args.status),
        reviewed_by=args.actor, reviewed_on=args.reviewed_on, uses=args.uses,
        terms_url=args.terms_url, attribution=args.attribution,
        raw_retention_days=args.raw_retention_days, note=args.note,
    )  # fmt: skip
    return _review(source)


async def _purge(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    source_id = (await _source(session, args.source)).id
    both = not (args.raw or args.staged)
    raw = staged = None
    if args.raw or both:
        raw = await service.purge_payloads(
            session, source_id=source_id, acquired_before=args.before
        )
    if args.staged or both:
        staged = await purge_staged_payloads(
            session, source_id=source_id, staged_before=args.before
        )
    return {"source": args.source, "raw_purged": raw, "staged_purged": staged}


async def _takedown(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    source_id = (await _source(session, args.source)).id
    season_id = None if args.season is None else await season_id_for(session, args.season)
    row = await service.record_takedown(
        session, source_id=source_id, season_id=season_id,
        action=_ACTIONS[args.source_command],
        reason=args.reason, actor=args.actor, effective_at=args.effective_at,
    )  # fmt: skip
    return {
        "takedown_id": str(row.id),
        "source": args.source,
        "season": args.season,
        "action": row.action,
        "effective_at": row.effective_at.isoformat(),
    }


async def _show(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    source = await session.get(Source, (await _source(session, args.source)).id)
    if source is None:  # pragma: no cover - found by slug in the same transaction
        raise CommandError("UNKNOWN_SOURCE", "The source does not exist.")
    withholds = await provenance.active_withholds(session, source.id)
    return {
        **_review(source),
        "name": source.name,
        "kind": source.kind,
        "terms_url": source.terms_url,
        "attribution": source.attribution,
        "raw_retention_days": source.raw_retention_days,
        "reviewed_by": source.terms_reviewed_by,
        "licence_note": source.licence_note,  # internal CLI: the reviewer's own note
        "withholds": [
            {"season_id": None if season_id is None else str(season_id), "since": at.isoformat()}
            for season_id, at in withholds
        ],
    }


HANDLERS: dict[str, Handler] = {
    "source register": _register,
    "source review": _review_cmd,
    "source purge": _purge,
    "source takedown": _takedown,
    "source reinstate": _takedown,
    "source show": _show,
}
READ_ONLY = frozenset({"source show"})
