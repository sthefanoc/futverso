"""Catalog domain errors (rendered as Problem Details by ``futverso.core.errors``).

Every detail is a fixed string: no slug, name, configuration value or PostgreSQL message
is ever echoed.
"""

from typing import ClassVar

from futverso.core.errors import AppError, ValidationErrorItem


class CatalogConflictError(AppError):
    status: ClassVar[int] = 409
    code: ClassVar[str] = "CATALOG_CONFLICT"


class SlugConflictError(CatalogConflictError):
    code: ClassVar[str] = "SLUG_CONFLICT"


class VersionConflictError(CatalogConflictError):
    code: ClassVar[str] = "VERSION_CONFLICT"


class SeasonLabelConflictError(CatalogConflictError):
    code: ClassVar[str] = "SEASON_LABEL_CONFLICT"


class AliasConflictError(CatalogConflictError):
    code: ClassVar[str] = "ALIAS_CONFLICT"


class SequenceConflictError(CatalogConflictError):
    """Two stages of a season, or two rounds of a stage, with the same sequence."""

    code: ClassVar[str] = "SEQUENCE_CONFLICT"


class ParticipationConflictError(CatalogConflictError):
    code: ClassVar[str] = "PARTICIPATION_CONFLICT"


class MembershipConflictError(CatalogConflictError):
    code: ClassVar[str] = "MEMBERSHIP_CONFLICT"


class RoundNumberConflictError(CatalogConflictError):
    code: ClassVar[str] = "ROUND_NUMBER_CONFLICT"


class CatalogValidationError(AppError):
    """The data violates a catalog rule (format, range or reference)."""

    status: ClassVar[int] = 422
    code: ClassVar[str] = "CATALOG_VALIDATION_ERROR"


class RulesetCompetitionMismatchError(CatalogValidationError):
    code: ClassVar[str] = "RULESET_COMPETITION_MISMATCH"


class UnknownReferenceError(CatalogValidationError):
    code: ClassVar[str] = "UNKNOWN_REFERENCE"


class SeasonMismatchError(CatalogValidationError):
    """A stage membership joins a stage and a participation of different seasons."""

    code: ClassVar[str] = "SEASON_MISMATCH"


class InvalidGroupAssignmentError(CatalogValidationError):
    """``group_code`` missing on a group stage member, or present on any other stage."""

    code: ClassVar[str] = "INVALID_GROUP_ASSIGNMENT"


class InvalidRulesetError(CatalogValidationError):
    """The ruleset configuration does not match ``RulesetConfigV1``."""

    code: ClassVar[str] = "INVALID_RULESET"

    def __init__(self, errors: list[ValidationErrorItem]) -> None:
        super().__init__("The ruleset configuration is invalid.")
        self.errors = errors
