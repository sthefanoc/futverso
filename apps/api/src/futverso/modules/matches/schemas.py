"""Match API DTOs (ADR-003): separate from the ORM models, read-only.

Never exposed: ``slot``, ``checksum``, ``note``, the generated ``sort_*`` columns,
``current_revision_id`` and the row timestamps; of the sources, only the display metadata of
``SourceRef`` (no payload, checksum, record id, licence note or terms URL). Timestamps
are serialized in UTC.
"""

import uuid
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from futverso.core.pagination import DEFAULT_LIMIT, Cursor, Limit
from futverso.modules.matches.models import MatchStatus, TimePrecision
from futverso.modules.matches.queries import MatchPage, MatchView, SourceRefView


class MatchListQuery(BaseModel):
    """Query parameters: unknown names (including ``from_``) are rejected with 422."""

    model_config = ConfigDict(extra="forbid")

    season_id: uuid.UUID | None = None
    stage_id: uuid.UUID | None = None
    round_id: uuid.UUID | None = None
    club_id: Annotated[
        uuid.UUID | None, Field(description="Matches where the club plays home or away.")
    ] = None
    status: MatchStatus | None = None
    from_: Annotated[
        date | None,
        Field(alias="from", description="Earliest local date, inclusive."),
    ] = None
    to: Annotated[date | None, Field(description="Latest local date, inclusive.")] = None
    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None

    @model_validator(mode="after")
    def _date_range(self) -> Self:
        if self.from_ is not None and self.to is not None and self.from_ > self.to:
            msg = "`from` must not be after `to`."
            raise ValueError(msg)
        return self


class MatchSide(BaseModel):
    participation_id: uuid.UUID
    club_id: uuid.UUID


class Kickoff(BaseModel):
    precision: TimePrecision
    local_date: date | None
    at: datetime | None = Field(description="Exact kickoff in UTC; null unless `exact`.")


class ScorePair(BaseModel):
    home: int
    away: int


class RevisionRef(BaseModel):
    version: int = Field(description="Revision number of this match (1..n).")
    dataset_version: int = Field(description="Dataset release that published it.")
    observed_at: datetime
    published_at: datetime


class SourceRef(BaseModel):
    source: str = Field(description="Slug of a source approved for display.")
    external_id: str = Field(description="The source's identifier of the match.")
    reference_uri: str | None = Field(description="Where the source published it, if given.")
    attribution: str | None = Field(description="Attribution the source requires, if any.")
    version: int = Field(description="Latest match revision this source backs (≤ revision).")

    @classmethod
    def build(cls, view: SourceRefView) -> "SourceRef":
        return cls(
            source=view.source,
            external_id=view.external_id,
            reference_uri=view.reference_uri,
            attribution=view.attribution,
            version=view.version,
        )


class ResultState(StrEnum):
    AVAILABLE = "available"
    WITHDRAWN = "withdrawn"  # a source takedown withholds the result (ADR-030)


def _utc(value: datetime | None) -> datetime | None:
    return None if value is None else value.astimezone(UTC)


def _pair(home: int | None, away: int | None) -> ScorePair | None:
    return None if home is None or away is None else ScorePair(home=home, away=away)


class Match(BaseModel):
    id: uuid.UUID
    season_id: uuid.UUID
    stage_id: uuid.UUID
    round_id: uuid.UUID | None
    leg: int | None
    home: MatchSide
    away: MatchSide
    result_state: ResultState = Field(
        description="`withdrawn` when a source takedown withholds the result: then "
        "`status`, `score`, `extra_time` and `penalties` are null and `counted` is false."
    )
    status: MatchStatus | None = Field(description="Null when the result is withdrawn.")
    kickoff: Kickoff
    venue_id: uuid.UUID | None
    neutral_venue: bool
    score: ScorePair | None = Field(description="Regular time, stoppage time included.")
    extra_time: ScorePair | None = Field(description="Goals scored in extra time only.")
    penalties: ScorePair | None = Field(description="Shoot-out; never counted as goals.")
    counted: bool = Field(description="Whether the result counts for standings.")
    revision: RevisionRef
    source_refs: list[SourceRef] = Field(
        description="Sources whose published records back this match, by source and id; "
        "empty when none is approved for display."
    )

    @classmethod
    def build(cls, view: MatchView) -> "Match":
        match, revision = view.match, view.revision
        shown = not view.result_withheld

        def result(home: int | None, away: int | None) -> ScorePair | None:
            return _pair(home, away) if shown else None

        return cls(
            id=match.id,
            season_id=match.season_id,
            stage_id=match.stage_id,
            round_id=match.round_id,
            leg=match.leg,
            home=MatchSide(participation_id=match.home_participation_id, club_id=view.home_club_id),
            away=MatchSide(participation_id=match.away_participation_id, club_id=view.away_club_id),
            result_state=ResultState.AVAILABLE if shown else ResultState.WITHDRAWN,
            status=MatchStatus(revision.status) if shown else None,
            kickoff=Kickoff(
                precision=TimePrecision(revision.time_precision),
                local_date=revision.local_date,
                at=_utc(revision.scheduled_at),
            ),
            venue_id=revision.venue_id,
            neutral_venue=revision.neutral_venue,
            score=result(revision.home_goals, revision.away_goals),
            extra_time=result(revision.home_extra_time_goals, revision.away_extra_time_goals),
            penalties=result(revision.home_penalties, revision.away_penalties),
            counted=revision.counted and shown,
            revision=RevisionRef(
                version=revision.version,
                dataset_version=revision.dataset_version,
                observed_at=revision.observed_at.astimezone(UTC),
                published_at=view.published_at.astimezone(UTC),
            ),
            source_refs=[SourceRef.build(ref) for ref in view.source_refs],
        )


class MatchListMeta(BaseModel):
    limit: int = Field(description="Page size used for this response.")
    dataset_version: int | None = Field(
        description="Latest dataset release when the page was read; null before the first."
    )


class MatchList(BaseModel):
    items: list[Match]
    next_cursor: str | None
    meta: MatchListMeta

    @classmethod
    def build(cls, page: MatchPage, limit: int) -> "MatchList":
        return cls(
            items=[Match.build(view) for view in page.items],
            next_cursor=page.next_cursor,
            meta=MatchListMeta(limit=limit, dataset_version=page.dataset_version),
        )
