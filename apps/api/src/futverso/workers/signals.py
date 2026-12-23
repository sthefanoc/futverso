"""Celery signal receivers: JSON logging setup and per-task log context.

Connected by :func:`connect_signals`, which the app factory calls (worker, beat and the
smoke CLI all build the app through it). Task arguments and return values are never logged.
"""

import logging
import time
from typing import Any

from celery.signals import setup_logging, task_postrun, task_prerun

from futverso.core.logging import configure_logging, task_context_var

logger = logging.getLogger("futverso.workers")

# Celery's own "Task ... succeeded in Xs: <return value>" line is emitted at INFO by this
# logger and includes the task result. Raising it to WARNING keeps results out of the logs
# (failures are still logged at ERROR); futverso.workers emits its own completion line.
TRACE_LOGGER = "celery.app.trace"

_started: dict[str, float] = {}
# Set by connect_signals() from the settings the app factory was given.
_log_level = logging.INFO


def configure_worker_logging(**_: Any) -> None:
    """Use the API's single-line JSON logging in worker and beat processes.

    Connecting a receiver to ``setup_logging`` stops Celery from installing its own
    handlers on the root logger.
    """
    configure_logging(_log_level)
    logging.getLogger(TRACE_LOGGER).setLevel(logging.WARNING)


def bind_task_context(task_id: str | None = None, task: Any = None, **_: Any) -> None:
    """Expose ``task_id`` and ``task_name`` to every log line emitted by the task."""
    if task_id is None:
        return
    name = str(getattr(task, "name", "unknown"))
    task_context_var.set((task_id, name))
    _started[task_id] = time.perf_counter()


def clear_task_context(task_id: str | None = None, state: str | None = None, **_: Any) -> None:
    """Log one completion line (state and duration only) and clear the task context."""
    started = _started.pop(task_id, None) if task_id is not None else None
    if started is not None:
        logger.info(
            "task finished",
            extra={
                "task_state": state,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
    task_context_var.set(None)


def connect_signals(log_level: int = logging.INFO) -> None:
    """Connect the receivers (idempotent: each uses a fixed ``dispatch_uid``).

    ``log_level`` is the level the JSON logging is configured with when Celery starts a
    worker or beat process (``LOG_LEVEL`` from the app's settings).
    """
    global _log_level
    _log_level = log_level
    setup_logging.connect(configure_worker_logging, dispatch_uid="futverso.setup_logging")
    task_prerun.connect(bind_task_context, dispatch_uid="futverso.task_prerun")
    task_postrun.connect(clear_task_context, dispatch_uid="futverso.task_postrun")
