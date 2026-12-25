"""Celery application factory (ADR-005).

Run with ``celery -A futverso.workers.celery_app worker`` (or ``beat``). The module-level
``app`` is created lazily on first access (PEP 562), so importing this module (tests,
type checking) does not read the environment.
"""

from typing import Any

from celery import Celery

from futverso.core.config import Settings, get_settings
from futverso.workers.scheduler import build_beat_schedule
from futverso.workers.signals import connect_signals

# Hard and soft per-task time limits (seconds). Tasks may override them. Both are only
# enforced by the prefork pool.
TASK_TIME_LIMIT = 300
TASK_SOFT_TIME_LIMIT = 240
# Redis transport: an unacknowledged message is redelivered after this many seconds. It
# must stay above every task's time limit, otherwise a long task would run twice at once.
VISIBILITY_TIMEOUT = 3600
RESULT_EXPIRES = 3600

_app: Celery | None = None


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Build a configured Celery application.

    ``REDIS_URL`` (broker and result backend) is unwrapped only here.
    """
    settings = settings or get_settings()
    connect_signals(settings.log_level_number)
    redis_url = settings.REDIS_URL.get_secret_value()
    app = Celery("futverso", include=["futverso.workers.tasks", "futverso.workers.ingestion"])
    app.conf.update(
        broker_url=redis_url,
        result_backend=redis_url,
        # JSON only: pickle is never accepted.
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        result_accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        # At-least-once delivery: ack after the task finishes and requeue if the worker
        # process dies. Every task must therefore be idempotent.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_time_limit=TASK_TIME_LIMIT,
        task_soft_time_limit=TASK_SOFT_TIME_LIMIT,
        result_expires=RESULT_EXPIRES,
        task_ignore_result=False,
        task_default_queue="default",
        broker_connection_retry_on_startup=True,
        worker_cancel_long_running_tasks_on_connection_loss=True,
        broker_transport_options={"visibility_timeout": VISIBILITY_TIMEOUT},
        result_backend_transport_options={"visibility_timeout": VISIBILITY_TIMEOUT},
        worker_hijack_root_logger=False,
        worker_send_task_events=False,
        task_send_sent_event=False,
        beat_schedule=build_beat_schedule(settings),
    )
    return app


def __getattr__(name: str) -> Any:
    """Create the process-wide ``app`` on first access (``celery -A`` resolves it here)."""
    global _app
    if name == "app":
        if _app is None:
            _app = create_celery_app()
        return _app
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)
