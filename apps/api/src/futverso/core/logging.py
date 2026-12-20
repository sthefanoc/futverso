"""Structured JSON logging built on the standard library."""

import json
import logging
import sys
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
)

_HANDLER_MARKER = "_futverso_handler"
_DELEGATED_LOGGERS = ("uvicorn", "uvicorn.error")
# Replaced by RequestContextMiddleware's access line (which omits query strings and client
# addresses), so it is silenced even if uvicorn is started without --no-access-log.
_SILENCED_LOGGERS = ("uvicorn.access",)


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
