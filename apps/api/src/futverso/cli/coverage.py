"""Admin CLI commands for coverage (tasks 03.5a and 03.5b, ADR-026).

- ``coverage show --season COMPETITION/LABEL`` prints the season's coverage report:
  read-only, it always runs in a transaction that is rolled back.
- ``coverage certify --season C/L --expect-report CHECKSUM --note TEXT --actor HANDLE``
  certifies the report whose checksum the actor read (``REPORT_STALE`` otherwise);
  ``COVERAGE_NOT_CERTIFIABLE`` lists the reasons that prevent it.
- ``coverage revoke --season C/L --note TEXT --actor HANDLE`` withdraws the latest
  certification (``NOT_CERTIFIED`` when there is none).
"""

import argparse
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli.common import CommandError, Handler, pattern, season
from futverso.cli.ingest import season_id_for
from futverso.core.config import Settings
from futverso.modules.coverage import certification
from futverso.modules.coverage.errors import NotCertifiableError
from futverso.modules.coverage.service import CoverageReport, season_coverage

CHECKSUM = re.compile(r"^[0-9a-f]{64}$")
NOTE_MAX = 500


def _note(raw: str) -> str:
    if not raw.strip() or len(raw) > NOTE_MAX:
        msg = f"a note is 1 to {NOTE_MAX} characters, not blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def add_commands(commands: Any, writer: Any) -> None:
    """Registers ``coverage show``, ``coverage certify`` and ``coverage revoke``."""
    coverage = commands.add_parser("coverage", help="Inspect and certify a season's coverage.")
    group = coverage.add_subparsers(dest="coverage_command", required=True, metavar="COMMAND")
    sub = group.add_parser("show", help="Print a season's coverage report (read-only).")
    sub.add_argument("--season", type=season, required=True, help="COMPETITION/LABEL")

    sub = writer(group, "certify", "Certify a season's coverage as of the report read.")
    sub.add_argument("--season", type=season, required=True, help="COMPETITION/LABEL")
    sub.add_argument(
        "--expect-report",
        type=pattern(CHECKSUM, "report checksum"),
        required=True,
        metavar="CHECKSUM",
        help="the report_checksum of the report certified (coverage show)",
    )
    sub.add_argument("--note", type=_note, required=True)

    sub = writer(group, "revoke", "Withdraw a season's latest certification.")
    sub.add_argument("--season", type=season, required=True, help="COMPETITION/LABEL")
    sub.add_argument("--note", type=_note, required=True)


async def _show(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    report = await season_coverage(session, await season_id_for(session, args.season))
    return report.as_dict()


def _outcome(report: CoverageReport, *, recorded: bool) -> dict[str, Any]:
    return {
        "recorded": recorded,
        "season_id": str(report.facts.id),
        "status": report.status.value,
        "data_version": report.data_version,
        "report_checksum": report.checksum(),
        "certification": report.certification_dict(),
    }


async def _certify(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    season_id = await season_id_for(session, args.season)
    try:
        outcome = await certification.certify(
            session, season_id, expected_checksum=args.expect_report, note=args.note,
            actor=args.actor,
        )  # fmt: skip
    except NotCertifiableError as exc:
        raise CommandError(exc.code, exc.detail, reasons=list(exc.reasons)) from None
    return {**_outcome(outcome.report, recorded=outcome.recorded),
            "already_certified": not outcome.recorded}  # fmt: skip


async def _revoke(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    season_id = await season_id_for(session, args.season)
    outcome = await certification.revoke(session, season_id, note=args.note, actor=args.actor)
    return _outcome(outcome.report, recorded=outcome.recorded)


HANDLERS: dict[str, Handler] = {
    "coverage show": _show,
    "coverage certify": _certify,
    "coverage revoke": _revoke,
}
READ_ONLY = frozenset({"coverage show"})
