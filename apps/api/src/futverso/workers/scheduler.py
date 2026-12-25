"""Celery beat schedule (exactly one beat process runs it; see ADR-005)."""

from typing import Any

from futverso.core.config import Settings

HEARTBEAT_TASK = "futverso.system.heartbeat"
SYNC_TASK = "futverso.ingestion.sync_scope"


def build_beat_schedule(settings: Settings) -> dict[str, dict[str, Any]]:
    """Return the beat schedule.

    A low-frequency heartbeat proves the beat -> broker -> worker path works. With
    ``INGEST_SCHEDULE_ENABLED`` (off by default), one ingestion sync per configured scope
    runs every ``INGEST_SYNC_INTERVAL_SECONDS`` (ADR-027). ``expires`` drops entries that
    were queued while no worker was free instead of letting a backlog build up.
    """
    interval = settings.WORKER_HEARTBEAT_SECONDS
    schedule: dict[str, dict[str, Any]] = {
        "system-heartbeat": {
            "task": HEARTBEAT_TASK,
            "schedule": interval,
            "options": {"expires": interval},
        }
    }
    if settings.INGEST_SCHEDULE_ENABLED:
        every = settings.INGEST_SYNC_INTERVAL_SECONDS
        for scope in settings.INGEST_SYNC_SCOPES:
            schedule[f"ingest-sync:{scope.source}:{scope.season_ref}"] = {
                "task": SYNC_TASK,
                "schedule": every,
                "kwargs": scope.model_dump(),
                "options": {"expires": every},
            }
    return schedule
