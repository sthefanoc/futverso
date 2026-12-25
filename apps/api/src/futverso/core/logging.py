"""Structured JSON logging built on the standard library."""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, TextIO, override

from futverso.core.request_id import get_request_id

# Extra attributes copied from log records into the JSON payload. Anything else passed via
# ``extra=`` is dropped, which keeps accidental secrets out of the logs.
EXTRA_FIELDS: tuple[str, ...] = (
    "method",
    "path",
    "status_code",
    "duration_ms",
    "error_type",
    "task_state",
    # Admin CLI audit line (futverso.cli.admin): who ran what, and how it ended.
    "command",
    "actor",
    "dry_run",
    "outcome",
    "exit_code",
    # Background jobs (futverso.workers, ADR-027): ids, codes and counters only.
    "job_id",
    "job_key",
    "attempt",
    "error_code",
    "run_id",
    "records_staged",
    "records_unchanged",
    "records_rejected",
    "retry_in_s",
)

# (task_id, task_name) of the Celery task running in this context, set by the worker
# signal handlers (futverso.workers.signals). Lives here so the formatter can read it
# without the core package importing the workers package.
task_context_var: ContextVar[tuple[str, str] | None] = ContextVar(
    "futverso_task_context", default=None
)

_HANDLER_MARKER = "_futverso_handler"
_DELEGATED_LOGGERS = ("uvicorn", "uvicorn.error")
# Replaced by RequestContextMiddleware's access line (which omits query strings and client
# addresses), so it is silenced even if uvicorn is started without --no-access-log.
_SILENCED_LOGGERS = ("uvicorn.access",)
# The HTTP client libraries log request URLs at INFO and DEBUG (ADR-028).
_QUIET_LOGGERS = ("httpx", "httpcore")


class JsonFormatter(logging.Formatter):
    """Render each record as a single-line JSON object."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or get_request_id(),
        }
        task = task_context_var.get()
        if task is not None:
            payload["task_id"], payload["task_name"] = task
        for field in EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: int | str = logging.INFO, stream: TextIO | None = None) -> None:
    """Install the JSON handler on the root logger.

    Idempotent: only handlers previously installed by this function are replaced, so
    handlers added by test tooling are preserved. Uvicorn loggers are routed through the
    root logger so that every line uses the same format; ``uvicorn.access`` is silenced
    because the request middleware emits its own access line.
    """
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARKER, False):
            root.removeHandler(existing)

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    setattr(handler, _HANDLER_MARKER, True)
    root.addHandler(handler)
    root.setLevel(level)

    for name in _DELEGATED_LOGGERS:
        delegated = logging.getLogger(name)
        delegated.handlers.clear()
        delegated.propagate = True

    for name in _SILENCED_LOGGERS:
        silenced = logging.getLogger(name)
        silenced.handlers.clear()
        silenced.propagate = False

    quiet_http_loggers()


def quiet_http_loggers() -> None:
    """Raise the HTTP client loggers to WARNING: they log request URLs (ADR-028). Also
    called by commands that send requests without ``configure_logging`` (the admin CLI)."""
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
