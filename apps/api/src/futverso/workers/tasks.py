"""System tasks with no external side effects.

Every task must be idempotent: delivery is at-least-once (``acks_late`` and
``reject_on_worker_lost``), so a task may run more than once for the same message.
Task names follow ``futverso.<module>.<action>`` and arguments are JSON-serializable.
"""

import logging
import re
from datetime import UTC, datetime

from celery import Task, shared_task

PING_TASK = "futverso.system.ping"
_ECHO_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

logger = logging.getLogger("futverso.workers")


def validate_echo(echo: str | None) -> str | None:
    """Return ``echo`` when it is ``None`` or a short safe token, otherwise raise ``ValueError``.

    The message never repeats the rejected value.
    """
    if echo is None:
        return None
    if not isinstance(echo, str) or not _ECHO_RE.fullmatch(echo):  # pyright: ignore[reportUnnecessaryIsInstance]  # JSON input is untyped at runtime
        msg = "echo must be 1-64 characters from [A-Za-z0-9._-]"
        raise ValueError(msg)
    return echo


@shared_task(bind=True, name=PING_TASK)
def ping(self: Task[..., dict[str, object]], echo: str | None = None) -> dict[str, object]:
    """Smoke task: return a pong without touching any external system.

    Idempotent: running it twice has no effect beyond two results (which expire).
    """
    return {
        "pong": True,
        "echo": validate_echo(echo),
        "task_id": self.request.id,
        "worker_time": datetime.now(UTC).isoformat(),
    }


@shared_task(name="futverso.system.heartbeat", ignore_result=True)
def heartbeat() -> None:
    """Beat heartbeat: log one line. Idempotent (a duplicate only adds a log line)."""
    logger.info("worker heartbeat")
