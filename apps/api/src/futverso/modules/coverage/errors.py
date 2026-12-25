"""Coverage domain errors (task 03.5b, ADR-026). Every detail is a fixed string."""

from typing import ClassVar

from futverso.core.errors import AppError


class ReportStaleError(AppError):
    """The report changed since the actor read it: nothing was certified."""

    status: ClassVar[int] = 409
    code: ClassVar[str] = "REPORT_STALE"

    def __init__(self) -> None:
        super().__init__("The coverage report changed since it was read; read it again.")


class NotCertifiableError(AppError):
    """The season has reasons other than ``NOT_CERTIFIED``: nothing was certified."""

    status: ClassVar[int] = 422
    code: ClassVar[str] = "COVERAGE_NOT_CERTIFIABLE"

    def __init__(self, reasons: tuple[str, ...]) -> None:
        super().__init__("The season is not ready for certification.")
        self.reasons = reasons


class NotCertifiedError(AppError):
    """There is no certification to revoke."""

    status: ClassVar[int] = 409
    code: ClassVar[str] = "NOT_CERTIFIED"

    def __init__(self) -> None:
        super().__init__("The season has no certification to revoke.")


class CertificationConflictError(AppError):
    """The season or a source disappeared while the certification was recorded."""

    status: ClassVar[int] = 409
    code: ClassVar[str] = "CERTIFICATION_CONFLICT"


_GONE = "The season or a source changed during the certification; try again."
CONSTRAINT_ERRORS: dict[str, AppError] = {
    "fk_season_certification_season_id_season": CertificationConflictError(_GONE),
    "fk_source_coverage_certification_id_season_certification": CertificationConflictError(_GONE),
    "fk_source_coverage_source_id_source": CertificationConflictError(_GONE),
}
