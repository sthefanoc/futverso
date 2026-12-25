"""Ingestion domain errors. Every detail is a fixed string (nothing is echoed)."""

from typing import ClassVar

from futverso.core.errors import AppError


class IngestionValidationError(AppError):
    status: ClassVar[int] = 422
    code: ClassVar[str] = "INGESTION_VALIDATION_ERROR"


class UnknownReferenceError(IngestionValidationError):
    code: ClassVar[str] = "UNKNOWN_REFERENCE"


class ProviderSourceMismatchError(IngestionValidationError):
    code: ClassVar[str] = "PROVIDER_SOURCE_MISMATCH"


class RunNotInScopeError(IngestionValidationError):
    code: ClassVar[str] = "RUN_NOT_IN_SCOPE"


class IngestionConflictError(AppError):
    status: ClassVar[int] = 409
    code: ClassVar[str] = "INGESTION_CONFLICT"


class SourceNotEnabledError(IngestionConflictError):
    """A non-synthetic source that is not in ``providers.REAL_SOURCES`` (ADR-031)."""

    code: ClassVar[str] = "SOURCE_NOT_ENABLED"


class FetchTooSoonError(IngestionConflictError):
    """A real source's scope was fetched less than its interval ago (decision N8)."""

    code: ClassVar[str] = "FETCH_TOO_SOON"


class RunInProgressError(IngestionConflictError):
    code: ClassVar[str] = "RUN_IN_PROGRESS"


class RunNotResumableError(IngestionConflictError):
    code: ClassVar[str] = "RUN_NOT_RESUMABLE"


class PlanStaleError(IngestionConflictError):
    """The stored verdicts no longer match the data (ADR-024): nothing was published."""

    code: ClassVar[str] = "PLAN_STALE"


class IngestionSourceError(IngestionConflictError):
    """The provider failed; ``provider_code`` is its fixed code (the run is ``failed``).

    ``retryable`` is the provider error's own flag: a transient failure (ADR-027);
    ``retry_after_s`` is the source's ``Retry-After``, when known (ADR-028)."""

    code: ClassVar[str] = "SOURCE_ERROR"

    def __init__(
        self, code: str, detail: str, *, retryable: bool = False, retry_after_s: float | None = None
    ) -> None:
        super().__init__(detail)
        self.provider_code = code
        self.retryable = retryable
        self.retry_after_s = retry_after_s


class UnknownSourceError(UnknownReferenceError):
    """No source has the slug (the code the admin CLI has always reported)."""

    code: ClassVar[str] = "UNKNOWN_SOURCE"


class IssueNotFoundError(AppError):
    status: ClassVar[int] = 404
    code: ClassVar[str] = "ISSUE_NOT_FOUND"


class IssueAlreadyResolvedError(IngestionConflictError):
    code: ClassVar[str] = "ISSUE_ALREADY_RESOLVED"


# Constraint (or unique index) name -> domain error; a unit test checks every unique and
# foreign-key constraint is listed. ``ck_*`` violations become IngestionValidationError.
CONSTRAINT_ERRORS: dict[str, AppError] = {
    "uq_ingestion_run_source_id_scope_running": RunInProgressError(
        "A run of this source and scope is already in progress."
    ),
    "fk_ingestion_run_source_id_source": UnknownReferenceError("The source does not exist."),
    "uq_staging_record_run_id_record_type_external_id": IngestionConflictError(
        "This record is already staged in this run."
    ),
    "fk_staging_record_run_source_ingestion_run": UnknownReferenceError(
        "The run does not exist for this source."
    ),
    "fk_staging_record_record_source_source_record": UnknownReferenceError(
        "The source record does not exist for this source."
    ),
    "fk_ingestion_issue_run_id_ingestion_run": UnknownReferenceError("The run does not exist."),
    "fk_ingestion_issue_record_run_staging_record": UnknownReferenceError(
        "The staged record does not exist in this run."
    ),
    "uq_ingestion_issue_open_record_code": IngestionConflictError(
        "This record already has an open issue with this code."
    ),
    "fk_staging_record_published_version_dataset_release": UnknownReferenceError(
        "The dataset release does not exist."
    ),
    "fk_staging_reconciliation_staging_record_id_staging_record": UnknownReferenceError(
        "The staged record does not exist."
    ),
    "fk_staging_reconciliation_match_id_match": UnknownReferenceError("The match does not exist."),
    "fk_staging_reconciliation_stage_id_stage": UnknownReferenceError("The stage does not exist."),
}
