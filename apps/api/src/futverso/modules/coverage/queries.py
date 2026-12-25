"""Coverage read services used by the public API (task 03.5b; read-only, never commit).

The report and ``meta.dataset_version`` are read from one ``REPEATABLE READ`` snapshot,
so the version reported is exactly the one the report reflects.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.coverage.service import CoverageReport, season_coverage
from futverso.modules.matches import public as matches


@dataclass(frozen=True, slots=True)
class CoverageView:
    report: CoverageReport
    dataset_version: int | None


async def get_season_coverage(session: AsyncSession, season_id: uuid.UUID) -> CoverageView:
    """The season's coverage report and the latest release, from one snapshot.

    Raises:
        NotFoundError: the season does not exist.
    """
    # Before the session's first statement; the pool restores the default level.
    await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    report = await season_coverage(session, season_id)
    return CoverageView(report, await matches.latest_dataset_version(session))
