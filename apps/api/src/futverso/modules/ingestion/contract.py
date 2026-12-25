"""The provider contract every ingestion adapter implements (ADR-022).

Adapters translate a source's own vocabulary into these DTOs; the DTO validators mirror
the ``match_revision`` CHECKs so an invalid row becomes an ingestion issue at staging
time, never a failure at publication. Rejected rows carry field locations and error
types only: no input value is ever kept (it could be licensed or personal data).
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, ClassVar, Protocol, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    NonNegativeInt,
    PositiveInt,
    StringConstraints,
    model_validator,
)

from futverso.modules.matches.models import MatchStatus, TimePrecision


def _plain(value: str) -> str:
    if value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("external id has surrounding whitespace or control characters")
    return value


# The provenance ``external_id_format`` CHECK: 1-200 characters, trimmed, no controls.
ExternalId = Annotated[str, StringConstraints(min_length=1, max_length=200), AfterValidator(_plain)]


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_utc)]


class Feature(StrEnum):
    FIXTURES = "fixtures"
    SCORES = "scores"


@dataclass(frozen=True, slots=True)
class Coverage:
    features: frozenset[Feature]
    supports_updated_since: bool
    max_page_size: int


class _Dto(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="forbid")


class ProviderCompetitionDTO(_Dto):
    external_id: ExternalId
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class ProviderSeasonDTO(_Dto):
    external_id: ExternalId
    competition_ref: ExternalId
    label: Annotated[str, StringConstraints(min_length=1, max_length=40)]


class ScorePairDTO(_Dto):
    home: NonNegativeInt
    away: NonNegativeInt


_SCORELESS = frozenset({MatchStatus.SCHEDULED, MatchStatus.POSTPONED, MatchStatus.CANCELLED})


class ProviderMatchDTO(_Dto):
    """One match as a source reports it, in the domain's status and precision vocabulary."""

    external_id: ExternalId
    competition_ref: ExternalId
    season_ref: ExternalId
    stage_ref: ExternalId | None = None
    round_ref: ExternalId | None = None
    leg: PositiveInt | None = None
    home_ref: ExternalId
    away_ref: ExternalId
    status: MatchStatus
    time_precision: TimePrecision
    scheduled_at: UtcDatetime | None = None
    local_date: date | None = None
    venue_ref: ExternalId | None = None
    regular: ScorePairDTO | None = None
    extra_time: ScorePairDTO | None = None
    penalties: ScorePairDTO | None = None
    source_updated_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.home_ref == self.away_ref:
            raise ValueError("a club cannot play itself")
        exact = self.scheduled_at is not None and self.local_date is not None
        date_only = self.scheduled_at is None and self.local_date is not None
        unknown = self.scheduled_at is None and self.local_date is None
        if not {
            TimePrecision.EXACT: exact,
            TimePrecision.DATE_ONLY: date_only,
            TimePrecision.UNKNOWN: unknown,
        }[self.time_precision]:
            raise ValueError("the kickoff columns do not match its precision")
        scores = (self.regular, self.extra_time, self.penalties)
        if self.status in _SCORELESS and any(score is not None for score in scores):
            raise ValueError("this status has no score")
        if self.status == MatchStatus.FINISHED and self.regular is None:
            raise ValueError("a finished match needs a score")
        if self.regular is None and (self.extra_time or self.penalties):
            raise ValueError("extra time and penalties need a regular score")
        if (
            self.status == MatchStatus.FINISHED
            and self.penalties is not None
            and self.penalties.home == self.penalties.away
        ):
            raise ValueError("a shoot-out has a winner")
        return self


@dataclass(frozen=True, slots=True)
class RawRecord:
    """The row as the source sent it (stored as the ``source_record`` payload)."""

    payload: dict[str, str | None]
    reference_uri: str | None
    line: int


@dataclass(frozen=True, slots=True)
class StagedItem:
    match: ProviderMatchDTO
    raw: RawRecord


class IssueCode(StrEnum):
    # Found by sync (03.1); never resolved automatically.
    INVALID_RECORD = "INVALID_RECORD"
    CONFLICTING_DUPLICATE = "CONFLICTING_DUPLICATE"
    # Found by reconciliation (ADR-023); resolved automatically once they no longer apply.
    UNRESOLVED_REFERENCES = "UNRESOLVED_REFERENCES"
    REFERENCE_INCONSISTENT = "REFERENCE_INCONSISTENT"
    MATCH_IDENTITY_MISMATCH = "MATCH_IDENTITY_MISMATCH"
    MATCH_NOT_MAPPED = "MATCH_NOT_MAPPED"
    STATUS_CONFLICT = "STATUS_CONFLICT"
    MATCH_RULE_VIOLATION = "MATCH_RULE_VIOLATION"
    STAGED_PAYLOAD_INVALID = "STAGED_PAYLOAD_INVALID"


RECONCILE_CODES = frozenset(IssueCode) - {IssueCode.INVALID_RECORD, IssueCode.CONFLICTING_DUPLICATE}


@dataclass(frozen=True, slots=True)
class FieldError:
    loc: str
    type: str


@dataclass(frozen=True, slots=True)
class RejectedRow:
    record_ref: str
    code: IssueCode
    fields: tuple[FieldError, ...]


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    rejected: list[RejectedRow] = field(default_factory=list[RejectedRow])
    next_cursor: str | None = None


class FootballProvider(Protocol):
    """One source. Optional data (lineups, statistics) become separate protocols when an
    adapter supports them."""

    @property
    def source_slug(self) -> str: ...

    @property
    def synthetic(self) -> bool:
        """Whether it serves fictional data: it must equal the source's ``is_synthetic``
        (ADR-031), so a synthetic provider never stages a real source, nor the reverse."""
        ...

    def capabilities(self) -> Coverage: ...

    async def list_competitions(self) -> list[ProviderCompetitionDTO]: ...

    async def list_seasons(self, competition_ref: str) -> list[ProviderSeasonDTO]: ...

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]: ...


class ProviderError(Exception):
    """A provider failure with a fixed code; never carries source data, paths or URLs.

    ``retry_after_s`` is the source's own ``Retry-After``, when it sent one (ADR-028)."""

    code: ClassVar[str] = "PROVIDER_ERROR"
    retryable: ClassVar[bool] = False

    def __init__(self, detail: str, *, retry_after_s: float | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.retry_after_s = retry_after_s


class ProviderUnavailableError(ProviderError):
    code: ClassVar[str] = "SOURCE_UNAVAILABLE"
    retryable: ClassVar[bool] = True


class ProviderSchemaError(ProviderError):
    code: ClassVar[str] = "INVALID_SCHEMA"


class InvalidCursorError(ProviderError):
    code: ClassVar[str] = "INVALID_CURSOR"
