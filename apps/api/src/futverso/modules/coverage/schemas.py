"""Coverage API DTOs (task 03.5b, ADR-026): the public view of a coverage report.

Never exposed: the report checksum, the ingestion scopes and their health, the actor and
the note of a certification, and every source not approved for display. A source is
``approved`` when it may be stored and displayed, ``restricted`` when it may only be
displayed.
"""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from futverso.modules.catalog.public import SeasonStatus, StageType
from futverso.modules.coverage.queries import CoverageView
from futverso.modules.coverage.rules import (
    CertificationState,
    CoverageStatus,
    Feature,
    FeatureStatus,
    ReasonCode,
    Severity,
    severity,
)


class LicenceState(StrEnum):
    APPROVED = "approved"
    RESTRICTED = "restricted"


class CoverageSeason(BaseModel):
    id: uuid.UUID
    competition: str = Field(description="The competition's slug.")
    label: str
    status: SeasonStatus


class CoverageReason(BaseModel):
    code: ReasonCode
    severity: Severity
    stage: str | None = Field(description="The stage's slug; null for a season-wide reason.")
    count: int | None = Field(description="How many offending items, where countable.")


class CoverageFeature(BaseModel):
    expected_count: int | None = Field(description="Null when the rules do not say.")
    observed_count: int
    status: FeatureStatus

    @classmethod
    def build(cls, feature: Feature) -> "CoverageFeature":
        return cls(
            expected_count=feature.expected, observed_count=feature.observed, status=feature.status
        )


class CardsFeature(BaseModel):
    required: bool = Field(description="A tie-breaker of the season needs card data.")
    status: FeatureStatus


class NotCollectedFeature(BaseModel):
    status: FeatureStatus


class CoverageFeatures(BaseModel):
    fixtures: CoverageFeature = Field(description="Matches, any status, against the rules.")
    scores: CoverageFeature = Field(description="Finished or awarded matches that count.")
    cards: CardsFeature
    player_stats: NotCollectedFeature


class StageCoverage(BaseModel):
    slug: str
    type: StageType
    expected_rounds: int | None
    rounds: int
    fixtures: CoverageFeature
    scores: CoverageFeature


class CoverageSource(BaseModel):
    source: str = Field(description="The source's slug (see /sources).")
    licence_state: LicenceState
    fixtures_observed: int
    scores_observed: int
    last_published_at: datetime
    attribution: str | None = Field(
        description="Credit to show next to the source's data (as in /sources)."
    )


class CoverageCertification(BaseModel):
    state: CertificationState
    data_version: int | None = Field(
        description="The data version of the latest certification or revocation."
    )
    recorded_at: datetime | None


class SeasonCoverage(BaseModel):
    season: CoverageSeason
    status: CoverageStatus = Field(description="complete only while certified.")
    ready_for_certification: bool
    data_version: int = Field(
        description="The last release that changed a match or adjustment of the season."
    )
    reasons: list[CoverageReason] = Field(description="By severity, code, then stage.")
    features: CoverageFeatures
    stages: list[StageCoverage]
    sources: list[CoverageSource] = Field(description="Sources approved for display, by slug.")
    certification: CoverageCertification


class CoverageMeta(BaseModel):
    dataset_version: int | None = Field(
        description="Latest dataset release when the report was read; null before the first."
    )
    generated_at: datetime


class SeasonCoverageResponse(BaseModel):
    data: SeasonCoverage
    meta: CoverageMeta

    @classmethod
    def build(cls, view: CoverageView) -> "SeasonCoverageResponse":
        report = view.report
        result, facts, latest = report.assessment, report.facts, report.latest
        codes = set(report.reason_codes())
        reasons = [
            CoverageReason(code=r.code, severity=severity(r.code), stage=r.stage, count=r.count)
            for r in result.reasons
            if r.code.value in codes
        ]
        data = SeasonCoverage(
            season=CoverageSeason(
                id=facts.id, competition=facts.competition, label=facts.label,
                status=facts.status,
            ),
            status=report.status,
            ready_for_certification=result.ready_for_certification,
            data_version=report.data_version,
            reasons=reasons,
            features=CoverageFeatures(
                fixtures=CoverageFeature.build(result.fixtures),
                scores=CoverageFeature.build(result.scores),
                cards=CardsFeature(
                    required=result.cards_required, status=FeatureStatus.NOT_COLLECTED
                ),
                player_stats=NotCollectedFeature(status=FeatureStatus.NOT_COLLECTED),
            ),
            stages=[
                StageCoverage(
                    slug=stage.slug, type=stage.type, expected_rounds=stage.expected_rounds,
                    rounds=stage.rounds, fixtures=CoverageFeature.build(stage.fixtures),
                    scores=CoverageFeature.build(stage.scores),
                )
                for stage in result.stages
            ],
            sources=[
                CoverageSource(
                    source=use.slug,
                    licence_state=LicenceState.APPROVED if use.publishable
                    else LicenceState.RESTRICTED,
                    fixtures_observed=len(use.fixtures), scores_observed=len(use.scores),
                    last_published_at=use.last_published_at.astimezone(UTC),
                    attribution=use.attribution,
                )
                for use in report.sources
                if use.displayable
            ],
            certification=CoverageCertification(
                state=report.certification,
                data_version=None if latest is None else latest.data_version,
                recorded_at=None if latest is None else latest.created_at.astimezone(UTC),
            ),
        )  # fmt: skip
        return cls(
            data=data,
            meta=CoverageMeta(dataset_version=view.dataset_version, generated_at=datetime.now(UTC)),
        )
