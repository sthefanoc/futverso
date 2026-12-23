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


class CatalogValidationError(AppError):
    """The data violates a catalog rule (format, range or reference)."""

    status: ClassVar[int] = 422
    code: ClassVar[str] = "CATALOG_VALIDATION_ERROR"


class RulesetCompetitionMismatchError(CatalogValidationError):
    code: ClassVar[str] = "RULESET_COMPETITION_MISMATCH"


class UnknownReferenceError(CatalogValidationError):
    code: ClassVar[str] = "UNKNOWN_REFERENCE"


class InvalidRulesetError(CatalogValidationError):
    """The ruleset configuration does not match ``RulesetConfigV1``."""

    code: ClassVar[str] = "INVALID_RULESET"

    def __init__(self, errors: list[ValidationErrorItem]) -> None:
        super().__init__("The ruleset configuration is invalid.")
        self.errors = errors
