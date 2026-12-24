"""The coverage report of one season (task 03.5a, ADR-026). Read-only; never commits.

The report is computed on read from the catalog, matches, provenance and ingestion
facades, in a fixed number of queries whatever the season's size. Its checksum is the
SHA-256 of its canonical JSON, so two reads of the same data version and ingestion state
give the same checksum.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import NotFoundError
from futverso.modules.catalog import public as catalog
from futverso.modules.catalog.public import SeasonFacts, SeasonStatus
from futverso.modules.coverage.rules import (
    Assessment,
    FeatureStatus,
    SeasonInputs,
    assess,
)
from futverso.modules.ingestion import public as ingestion
from futverso.modules.matches import public as matches
from futverso.modules.provenance import public as provenance


@dataclass(slots=True)
class _SourceUse:
    slug: str
    licence_status: str
    publishable: bool
    fixtures: set[uuid.UUID]
    scores: set[uuid.UUID]
    last_published_at: datetime


@dataclass(frozen=True, slots=True)
class CoverageReport:
    facts: SeasonFacts
    data_version: int
    assessment: Assessment
    sources: tuple[_SourceUse, ...]
    scopes: tuple[tuple[uuid.UUID, str], ...]
    health: ingestion.ScopeHealth

    def _body(self) -> dict[str, Any]:
        facts, result, health = self.facts, self.assessment, self.health
        return {
            "season": {
                "id": str(facts.id),
                "competition": facts.competition,
                "label": facts.label,
                "status": facts.status.value,
            },
            "data_version": self.data_version,
            "status": result.status.value,
            "ready_for_certification": result.ready_for_certification,
            "reasons": [reason.as_dict() for reason in result.reasons],
            "features": {
                "fixtures": result.fixtures.as_dict(),
                "scores": result.scores.as_dict(),
                "cards": {
                    "required": result.cards_required,
                    "status": FeatureStatus.NOT_COLLECTED.value,
                },
                "player_stats": {"status": FeatureStatus.NOT_COLLECTED.value},
            },
            "stages": [stage.as_dict() for stage in result.stages],
            "sources": [
                {
                    "source": use.slug,
                    "licence_status": use.licence_status,
                    "fixtures_observed": len(use.fixtures),
                    "scores_observed": len(use.scores),
                    "last_published_at": use.last_published_at.isoformat(),
                }
                for use in self.sources
            ],
            "ingestion": {
                "scopes": [{"source_id": str(s), "scope": scope} for s, scope in self.scopes],
                "open_errors": health.open_errors,
                "open_warnings": health.open_warnings,
                "quarantined": health.quarantined,
                "unpublished": health.unpublished,
            },
        }

    def as_dict(self) -> dict[str, Any]:
        body = self._body()
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return {**body, "report_checksum": hashlib.sha256(canonical.encode()).hexdigest()}

    def summary(self) -> dict[str, Any]:
        """What ``ingest report`` and ``ingest approve`` print about a season."""
        result = self.assessment
        return {
            "season_id": str(self.facts.id),
            "status": result.status.value,
            "ready_for_certification": result.ready_for_certification,
            "reasons": [reason.code.value for reason in result.reasons],
            "fixtures": result.fixtures.as_dict(),
            "scores": result.scores.as_dict(),
        }


async def _sources(session: AsyncSession, season_id: uuid.UUID) -> list[_SourceUse]:
    revisions = await matches.season_revision_sources(session, season_id)
    by_record = await provenance.record_sources(
        session, sorted({r.source_record_id for r in revisions}, key=str)
    )
    uses: dict[uuid.UUID, _SourceUse] = {}
    for revision in revisions:
        source = by_record[revision.source_record_id]
        use = uses.get(source.id)
        if use is None:
            use = uses[source.id] = _SourceUse(
                source.slug, source.licence_status.value, source.publishable, set(), set(),
                revision.last_published_at,
            )  # fmt: skip
        use.fixtures.add(revision.match_id)
        if revision.counted:
            use.scores.add(revision.match_id)
        use.last_published_at = max(use.last_published_at, revision.last_published_at)
    return sorted(uses.values(), key=lambda use: use.slug)


async def season_coverage(session: AsyncSession, season_id: uuid.UUID) -> CoverageReport:
    """The season's coverage report, computed now.

    Raises:
        NotFoundError: the season does not exist.
    """
    facts = await catalog.season_facts(session, season_id)
    if facts is None:
        raise NotFoundError("Season not found.")
    season_matches = await matches.season_match_facts(session, season_id)
    sources = await _sources(session, season_id)
    scopes = await ingestion.linked_scopes(session, season_id)
    health = await ingestion.scope_health(session, scopes)
    assessment = assess(
        SeasonInputs(
            completed=facts.status == SeasonStatus.COMPLETED,
            stages=facts.stages,
            matches=season_matches,
            structure_issues=len(facts.structure_issues),
            unapproved_sources=sum(not use.publishable for use in sources),
            open_errors=health.open_errors,
            quarantined=health.quarantined,
            unpublished=health.unpublished,
        )
    )
    data_version = await matches.season_data_version(
        session, season_id, [stage.id for stage in facts.stages]
    )
    return CoverageReport(facts, data_version, assessment, tuple(sources), tuple(scopes), health)
