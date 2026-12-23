"""Match domain errors (rendered as Problem Details by ``futverso.core.errors``).

Every detail is a fixed string: no identifier, score or PostgreSQL message is echoed.
"""

from typing import ClassVar

from futverso.core.errors import AppError


class MatchValidationError(AppError):
    """The data violates a match rule (format, range or reference)."""

    status: ClassVar[int] = 422
    code: ClassVar[str] = "MATCH_VALIDATION_ERROR"


class InvalidStatusTransitionError(MatchValidationError):
    code: ClassVar[str] = "INVALID_STATUS_TRANSITION"


class InvalidScoreError(MatchValidationError):
    code: ClassVar[str] = "INVALID_SCORE"


class InvalidLegError(MatchValidationError):
    code: ClassVar[str] = "INVALID_LEG"


class NotStageMemberError(MatchValidationError):
    """A participant of the match is not a member of its stage."""

    code: ClassVar[str] = "NOT_STAGE_MEMBER"


class InvalidAdjustmentError(MatchValidationError):
    """A point adjustment violates a rule (points, reason, dates or lineage)."""

    code: ClassVar[str] = "INVALID_ADJUSTMENT"


class UnknownReferenceError(MatchValidationError):
    code: ClassVar[str] = "UNKNOWN_REFERENCE"


class MatchConflictError(AppError):
    status: ClassVar[int] = 409
    code: ClassVar[str] = "MATCH_CONFLICT"


class MatchVersionConflictError(MatchConflictError):
    """The match moved on since the caller read it (optimistic concurrency)."""

    code: ClassVar[str] = "VERSION_CONFLICT"


class SlotConflictError(MatchConflictError):
    """The stage already has a different match in this slot."""

    code: ClassVar[str] = "SLOT_CONFLICT"


_NOT_MEMBER = "A participant is not a member of the stage."
_UNKNOWN_STAGE = "The stage does not exist for this season."

# Constraint name -> domain error. Every unique and foreign-key constraint of the match
# tables is listed (a unit test checks it); ``ck_*`` violations become MatchValidationError.
CONSTRAINT_ERRORS: dict[str, AppError] = {
    "uq_match_stage_id_slot": SlotConflictError("The stage already has a match in this slot."),
    "uq_match_revision_match_id_version": MatchVersionConflictError(
        "The match was revised concurrently."
    ),
    "uq_match_revision_match_id_dataset_version": MatchVersionConflictError(
        "The match already has a revision in this release."
    ),
    "fk_match_stage_id_season_id_stage": UnknownReferenceError(_UNKNOWN_STAGE),
    "fk_match_round_id_stage_id_round": UnknownReferenceError(
        "The round does not exist in this stage."
    ),
    "fk_match_stage_id_home_participation_id_stage_membership": NotStageMemberError(_NOT_MEMBER),
    "fk_match_stage_id_away_participation_id_stage_membership": NotStageMemberError(_NOT_MEMBER),
    "fk_match_current_revision_id_id_match_revision": MatchValidationError(
        "The match must point at one of its own revisions."
    ),
    "fk_match_revision_match_id_match": UnknownReferenceError("The match does not exist."),
    "fk_match_revision_dataset_version_dataset_release": UnknownReferenceError(
        "The release does not exist."
    ),
    "fk_match_revision_venue_id_venue": UnknownReferenceError("The venue does not exist."),
    "fk_match_revision_source_record_id_source_record": UnknownReferenceError(
        "The source record does not exist."
    ),
    # Point adjustments (02.4b, ADR-019).
    "uq_point_adjustment_supersedes_id": MatchVersionConflictError(
        "The adjustment was already superseded."
    ),
    "uq_point_adjustment_stage_id_slot": SlotConflictError(
        "The stage already has an adjustment in this slot."
    ),
    "fk_point_adjustment_stage_id_participation_id_stage_membership": NotStageMemberError(
        "The participant is not a member of the stage."
    ),
    "fk_point_adjustment_effective_round_id_stage_id_round": UnknownReferenceError(
        "The round does not exist in this stage."
    ),
    "fk_point_adjustment_supersedes_lineage": UnknownReferenceError(
        "The superseded adjustment does not exist for this stage member."
    ),
    "fk_point_adjustment_source_record_id_source_record": UnknownReferenceError(
        "The source record does not exist."
    ),
    "fk_point_adjustment_dataset_version_dataset_release": UnknownReferenceError(
        "The release does not exist."
    ),
}
