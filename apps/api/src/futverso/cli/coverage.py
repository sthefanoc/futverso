"""Admin CLI command for coverage (task 03.5a, ADR-026).

``coverage show --season COMPETITION/LABEL`` prints the season's coverage report:
read-only, it always runs in a transaction that is rolled back.
"""

import argparse
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli.common import Handler, season
from futverso.cli.ingest import season_id_for
from futverso.core.config import Settings
from futverso.modules.coverage.service import season_coverage


def add_commands(commands: Any) -> None:
    """Registers ``coverage show``."""
    coverage = commands.add_parser("coverage", help="Inspect a season's coverage.")
    group = coverage.add_subparsers(dest="coverage_command", required=True, metavar="COMMAND")
    sub = group.add_parser("show", help="Print a season's coverage report (read-only).")
    sub.add_argument("--season", type=season, required=True, help="COMPETITION/LABEL")


async def _show(
    args: argparse.Namespace, session: AsyncSession, settings: Settings
) -> dict[str, Any]:
    del settings
    report = await season_coverage(session, await season_id_for(session, args.season))
    return report.as_dict()


HANDLERS: dict[str, Handler] = {"coverage show": _show}
READ_ONLY = frozenset(HANDLERS)
