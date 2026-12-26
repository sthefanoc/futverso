"""The coverage report of one season (tasks 03.5a and 03.5b, ADR-026). Read-only.

The report is computed on read from the catalog, matches, provenance and ingestion
facades, in a fixed number of queries whatever the season's size. Its checksum is the
SHA-256 of its canonical JSON, so two reads of the same data version and ingestion state
give the same checksum.

The season's latest certification row is read with it and applied on top: a certified
season reads ``complete`` without ``NOT_CERTIFIED``. The checksum covers the computed
report only, never the certification, so certifying does not change it.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import NotFoundError
from futverso.modules.catalog import public as catalog
from futverso.modules.catalog.public import SeasonFacts, SeasonStatus
from futverso.modules.coverage.models import SeasonCertification
from futverso.modules.coverage.rules import (
    Assessment,
    CertificationState,
    CoverageStatus,
    FeatureStatus,
    ReasonCode,
    SeasonInputs,
    assess,
    certification_state,
)
from futverso.modules.ingestion import public as ingestion
from futverso.modules.matches import public as matches
from futverso.modules.provenance import public as provenance


@dataclass(slots=True)
class _SourceUse:
    id: uuid.UUID
    slug: str
    licence_status: str
    publishable: bool
    displayable: bool  # approved for display: the only sources the public API shows
    attribution: str | None  # shown by the public API only (not in the report checksum)
    fixtures: set[uuid.UUID]
    scores: set[uuid.UUID]
    last_published_at: datetime


@dataclass(frozen=True, slots=True)
class CertificationFact:
    """The season's latest certification row."""

    id: uuid.UUID
    action: str
    data_version: int
    report_checksum: str | None
    note: str
    actor: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CoverageReport:
    facts: SeasonFacts
    data_version: int
    assessment: Assessment
    sources: tuple[_SourceUse, ...]
    scopes: tuple[tuple[uuid.UUID, str], ...]
    health: ingestion.ScopeHealth
    latest: CertificationFact | None = None

    @property
    def certification(self) -> CertificationState:
        latest = self.latest
        return certification_state(
            None if latest is None else latest.action,
            None if latest is None else latest.data_version,
            self.data_version,
            ready=self.assessment.ready_for_certification,
        )

    @property
    def status(self) -> CoverageStatus:
        """``complete`` while certified, otherwise the computed status."""
        if self.certification == CertificationState.CERTIFIED:
            return CoverageStatus.COMPLETE
        return self.assessment.status

    def reason_codes(self) -> list[str]:
        """The reasons' codes; ``NOT_CERTIFIED`` is dropped while certified."""
        certified = self.certification == CertificationState.CERTIFIED
        return [
            reason.code.value
            for reason in self.assessment.reasons
            if not (certified and reason.code == ReasonCode.NOT_CERTIFIED)
        ]

    def checksum(self) -> str:
        canonical = json.dumps(
            self._body(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(canonical.encode()).hexdigest()

    def certification_dict(self) -> dict[str, Any]:
        latest = self.latest
        return {
            "state": self.certification.value,
            "action": None if latest is None else latest.action,
            "data_version": None if latest is None else latest.data_version,
            "report_checksum": None if latest is None else latest.report_checksum,
            "actor": None if latest is None else latest.actor,
            "note": None if latest is None else latest.note,
            "recorded_at": None if latest is None else latest.created_at.isoformat(),
        }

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
        codes = set(self.reason_codes())
        return {
            **body,
            "status": self.status.value,
            "reasons": [reason for reason in body["reasons"] if reason["code"] in codes],
            "report_checksum": self.checksum(),
            "certification": self.certification_dict(),
        }

    def summary(self) -> dict[str, Any]:
        """What ``ingest report`` and ``ingest approve`` print about a season."""
        result = self.assessment
        return {
            "season_id": str(self.facts.id),
            "status": self.status.value,
            "ready_for_certification": result.ready_for_certification,
            "certification": self.certification.value,
            "reasons": self.reason_codes(),
            "fixtures": result.fixtures.as_dict(),
            "scores": result.scores.as_dict(),
        }


async def _sources(
    session: AsyncSession, season_id: uuid.UUID, withheld: set[uuid.UUID]
) -> list[_SourceUse]:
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
                source.id, source.slug, source.licence_status.value, source.publishable,
                source.allows_display, source.attribution, set(), set(),
                revision.last_published_at,
            )  # fmt: skip
        use.fixtures.add(revision.match_id)
        if revision.counted and revision.match_id not in withheld:
            use.scores.add(revision.match_id)
        use.last_published_at = max(use.last_published_at, revision.last_published_at)
    return sorted(uses.values(), key=lambda use: use.slug)


async def latest_certification(
    session: AsyncSession, season_id: uuid.UUID
) -> CertificationFact | None:
    """The season's latest certification row (by ``seq``), or ``None``. One query."""
    row = await session.scalar(
        select(SeasonCertification)
        .where(SeasonCertification.season_id == season_id)
        .order_by(SeasonCertification.seq.desc())
        .limit(1)
    )
    if row is None:
        return None
    return CertificationFact(
        row.id, row.action, row.data_version, row.report_checksum, row.note, row.actor,
        row.created_at,
    )  # fmt: skip


async def season_coverage(session: AsyncSession, season_id: uuid.UUID) -> CoverageReport:
    """The season's coverage report, computed now.

    Raises:
        NotFoundError: the season does not exist.
    """
    facts = await catalog.season_facts(session, season_id)
    if facts is None:
        raise NotFoundError("Season not found.")
    season_matches = await matches.season_match_facts(session, season_id)
    # A takedown (ADR-030) withholds results: they count as no score, and block.
    hidden = await provenance.withheld_records(
        session, [(m.source_record_id, season_id) for m in season_matches if m.source_record_id]
    )
    withheld = {m.id for m in season_matches if (m.source_record_id, season_id) in hidden}
    season_matches = [replace(m, counted=False) if m.id in withheld else m for m in season_matches]
    sources = await _sources(session, season_id, withheld)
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
            withheld=len(withheld),
        )
    )
    data_version = await matches.season_data_version(
        session, season_id, [stage.id for stage in facts.stages]
    )
    latest = await latest_certification(session, season_id)
    return CoverageReport(
        facts, data_version, assessment, tuple(sources), tuple(scopes), health, latest
    )
