"""Provenance domain errors. Every detail is a fixed string (nothing is echoed)."""

from typing import ClassVar

from futverso.core.errors import AppError


class ProvenanceValidationError(AppError):
    status: ClassVar[int] = 422
    code: ClassVar[str] = "PROVENANCE_VALIDATION_ERROR"


class UnknownReferenceError(ProvenanceValidationError):
    code: ClassVar[str] = "UNKNOWN_REFERENCE"


class InvalidMappingTransitionError(ProvenanceValidationError):
    code: ClassVar[str] = "INVALID_MAPPING_TRANSITION"


class TakedownSeasonUnknownError(ProvenanceValidationError):
    code: ClassVar[str] = "TAKEDOWN_SEASON_UNKNOWN"


class ProvenanceConflictError(AppError):
    status: ClassVar[int] = 409
    code: ClassVar[str] = "PROVENANCE_CONFLICT"


class SourceUsageNotPermittedError(ProvenanceConflictError):
    """The source's licence does not allow this use (ADR-018)."""

    code: ClassVar[str] = "SOURCE_USAGE_NOT_PERMITTED"


class SlugConflictError(ProvenanceConflictError):
    code: ClassVar[str] = "SLUG_CONFLICT"


class MappingConflictError(ProvenanceConflictError):
    """The key already has a proposed or confirmed mapping."""

    code: ClassVar[str] = "MAPPING_CONFLICT"


class TakedownNotActiveError(ProvenanceConflictError):
    """A reinstate with no withhold in effect to lift (ADR-030)."""

    code: ClassVar[str] = "TAKEDOWN_NOT_ACTIVE"


# Constraint (or unique index) name -> domain error; a unit test checks every unique and
# foreign-key constraint is listed. ``ck_*`` violations become ProvenanceValidationError.
CONSTRAINT_ERRORS: dict[str, AppError] = {
    "uq_source_slug": SlugConflictError("A source with this slug already exists."),
    "uq_source_record_source_id_record_type_external_id_checksum": ProvenanceConflictError(
        "This record already exists."
    ),
    "uq_external_mapping_source_id_entity_type_external_id": MappingConflictError(
        "This external id already has an active mapping."
    ),
    "fk_source_record_source_id_source": UnknownReferenceError("The source does not exist."),
    "fk_external_mapping_source_id_source": UnknownReferenceError("The source does not exist."),
    "fk_source_takedown_source_id_source": UnknownReferenceError("The source does not exist."),
    "fk_external_mapping_source_record_id_source_record": UnknownReferenceError(
        "The source record does not exist."
    ),
}
