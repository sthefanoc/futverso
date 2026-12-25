"""Provenance ORM models (ADR-018).

A leaf module: it imports only ``futverso.core``. The catalog and matches models import
it to register the ``source`` and ``source_record`` tables their foreign keys reference.

``source`` is mutable (licence reviews) but never deleted and its slug, kind and
``is_synthetic`` never change; ``source_record`` is immutable except for purging its raw
payload; ``external_mapping`` keeps its history as rows (a guarded lifecycle);
``source_takedown`` is append-only (ADR-030). Database triggers enforce all four.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from futverso.core.db import Base, TimestampMixin


class SourceKind(StrEnum):
    API = "api"
    DATASET = "dataset"
    OFFICIAL = "official"
    MANUAL = "manual"


class LicenceStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class TakedownAction(StrEnum):
    WITHHOLD = "withhold"
    REINSTATE = "reinstate"


class MappingEntity(StrEnum):
    COMPETITION = "competition"
    SEASON = "season"
    STAGE = "stage"
    ROUND = "round"
    CLUB = "club"
    VENUE = "venue"
    MATCH = "match"


class MappingStatus(StrEnum):
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    RETIRED = "retired"


USES = (
    "allows_storage",
    "allows_display",
    "allows_redistribution",
    "allows_derived",
    "allows_ml",
    "allows_fantasy",
)
# Raw payloads are capped at this canonical JSON size (checked by the service). The CHECK
# is a backstop at twice the cap: jsonb's text form adds a space after every ':' and ','
# so it is longer than the canonical form, but never more than twice as long.
MAX_PAYLOAD_BYTES = 262_144
_MAX_PAYLOAD_TEXT_BYTES = 2 * MAX_PAYLOAD_BYTES
HANDLE_PATTERN = r"^[a-z][a-z0-9._:-]{0,79}$"
# A synthetic source may only point at the reserved .example domain (RFC 2606).
_FICTIONAL_URL = r"^https://([a-z0-9-]+\.)*example(/|$)"
_EXTERNAL_ID_CHECK = (
    "external_id <> '' AND btrim(external_id) = external_id AND external_id !~ '[[:cntrl:]]'"
)


def _in_list(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


def _https(column: str) -> str:
    return f"{column} IS NULL OR {column} ~ '^https://'"


def _not_blank(column: str) -> str:
    return f"{column} IS NULL OR btrim({column}) <> ''"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )


class Source(TimestampMixin, Base):
    """A data source and its licence review: what Futverso may do with its data."""

    __tablename__ = "source"
    __table_args__ = (
        CheckConstraint(r"slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="slug_format"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        CheckConstraint(_in_list("kind", SourceKind), name="kind_valid"),
        CheckConstraint(_in_list("licence_status", LicenceStatus), name="licence_status_valid"),
        CheckConstraint(_https("homepage_url"), name="homepage_url_https"),
        CheckConstraint(_https("terms_url"), name="terms_url_https"),
        CheckConstraint(_not_blank("attribution"), name="attribution_not_blank"),
        CheckConstraint(_not_blank("licence_note"), name="licence_note_not_blank"),
        CheckConstraint("raw_retention_days >= 0", name="raw_retention_non_negative"),
        CheckConstraint(
            "(terms_reviewed_on IS NULL) = (terms_reviewed_by IS NULL)", name="review_paired"
        ),
        CheckConstraint(f"terms_reviewed_by ~ '{HANDLE_PATTERN}'", name="reviewed_by_format"),
        CheckConstraint(
            "licence_status = 'approved' OR NOT (" + " OR ".join(USES) + ")",
            name="uses_require_approval",
        ),
        CheckConstraint(
            "licence_status <> 'approved' OR is_synthetic"
            " OR (terms_url IS NOT NULL AND terms_reviewed_on IS NOT NULL)",
            name="approved_requires_review",
        ),
        CheckConstraint(
            f"NOT is_synthetic OR ((terms_url IS NULL OR terms_url ~ '{_FICTIONAL_URL}')"
            f" AND (homepage_url IS NULL OR homepage_url ~ '{_FICTIONAL_URL}'))",
            name="synthetic_urls_fictional",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    homepage_url: Mapped[str | None] = mapped_column(String(2048))
    terms_url: Mapped[str | None] = mapped_column(String(2048))
    licence_status: Mapped[str] = mapped_column(String(16), server_default=text("'pending'"))
    allows_storage: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    allows_display: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    allows_redistribution: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    allows_derived: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    allows_ml: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    allows_fantasy: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    attribution: Mapped[str | None] = mapped_column(String(500))
    raw_retention_days: Mapped[int | None] = mapped_column(Integer)
    terms_reviewed_on: Mapped[date | None] = mapped_column(Date)
    terms_reviewed_by: Mapped[str | None] = mapped_column(String(80))
    licence_note: Mapped[str | None] = mapped_column(String(500))
    is_synthetic: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class SourceRecord(Base):
    """One raw observation of a source, deduplicated by checksum. Never deleted.

    ``payload`` is kept only when the source allows storage, and may later be purged
    (``payload_purged_at``); the checksum always stays.
    """

    __tablename__ = "source_record"
    __table_args__ = (
        UniqueConstraint("source_id", "record_type", "external_id", "checksum"),
        UniqueConstraint("id", "source_id"),  # target of staging_record's composite key
        Index("ix_source_record_source_id_acquired_at", "source_id", "acquired_at"),
        CheckConstraint(r"record_type ~ '^[a-z][a-z0-9_]{0,31}$'", name="record_type_format"),
        CheckConstraint(_EXTERNAL_ID_CHECK, name="external_id_format"),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="checksum_format"),
        CheckConstraint(
            "acquired_at BETWEEN '2000-01-01 00:00:00+00' AND '2199-12-31 23:59:59+00'",
            name="acquired_at_plausible",
        ),
        # No userinfo, query or fragment: a reference can never carry a credential.
        CheckConstraint(
            r"reference_uri ~ '^https://[^/?#@[:space:]]+(/[^?#[:space:]]*)?$'",
            name="reference_uri_format",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_is_object"),
        CheckConstraint(
            f"octet_length(payload::text) <= {_MAX_PAYLOAD_TEXT_BYTES}", name="payload_size"
        ),
        CheckConstraint(
            "payload_purged_at IS NULL OR payload IS NULL", name="purged_has_no_payload"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id", ondelete="RESTRICT"))
    record_type: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(200))
    checksum: Mapped[str] = mapped_column(CHAR(64))
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reference_uri: Mapped[str | None] = mapped_column(String(2048))
    # ``none_as_null``: Python None is SQL NULL (absent or purged), never JSON null.
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    payload_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExternalMapping(TimestampMixin, Base):
    """``(source, entity type, external id) -> canonical id``, reviewed by a person.

    At most one proposed or confirmed mapping per key (a partial unique index); rejected
    and retired rows stay as history. ``canonical_id`` has no foreign key (it points at
    one of several tables): the service checks it exists.
    """

    __tablename__ = "external_mapping"
    __table_args__ = (
        Index(
            "uq_external_mapping_source_id_entity_type_external_id",
            "source_id",
            "entity_type",
            "external_id",
            unique=True,
            postgresql_where=text("status IN ('proposed', 'confirmed')"),
        ),
        Index("ix_external_mapping_entity_type_canonical_id", "entity_type", "canonical_id"),
        CheckConstraint(_in_list("entity_type", MappingEntity), name="entity_type_valid"),
        CheckConstraint(_in_list("status", MappingStatus), name="status_valid"),
        CheckConstraint(_EXTERNAL_ID_CHECK, name="external_id_format"),
        CheckConstraint(f"proposed_by ~ '{HANDLE_PATTERN}'", name="proposed_by_format"),
        CheckConstraint(f"reviewed_by ~ '{HANDLE_PATTERN}'", name="reviewed_by_format"),
        CheckConstraint(
            "(status = 'proposed') = (reviewed_by IS NULL)", name="review_matches_status"
        ),
        CheckConstraint("(reviewed_by IS NULL) = (reviewed_at IS NULL)", name="review_paired"),
        CheckConstraint(_not_blank("note"), name="note_not_blank"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id", ondelete="RESTRICT"))
    entity_type: Mapped[str] = mapped_column(String(16))
    external_id: Mapped[str] = mapped_column(String(200))
    canonical_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(String(16), server_default=text("'proposed'"))
    proposed_by: Mapped[str] = mapped_column(String(80))
    reviewed_by: Mapped[str | None] = mapped_column(String(80))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_record_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_record.id", ondelete="RESTRICT")
    )
    note: Mapped[str | None] = mapped_column(String(500))


class SourceTakedown(Base):
    """One takedown decision on a source, or on one season of it (ADR-030). Append-only.

    The latest row (by ``effective_at``, then ``seq``) of each (source, season) in effect
    wins: ``withhold`` hides the results its matches publish, ``reinstate`` lifts it.
    ``season_id`` has no foreign key (this module stays a leaf): the service checks it.
    ``reason`` summarises the request and never holds the requester's personal data.
    """

    __tablename__ = "source_takedown"
    __table_args__ = (
        Index("ix_source_takedown_source_id_season_id_seq", "source_id", "season_id", "seq"),
        CheckConstraint(_in_list("action", TakedownAction), name="action_valid"),
        CheckConstraint("btrim(reason) <> '' AND reason !~ '[[:cntrl:]]'", name="reason_not_blank"),
        CheckConstraint(f"actor ~ '{HANDLE_PATTERN}'", name="actor_format"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id", ondelete="RESTRICT"))
    season_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(80))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
