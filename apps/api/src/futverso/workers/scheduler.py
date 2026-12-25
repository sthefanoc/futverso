"""Celery beat schedule (exactly one beat process runs it; see ADR-005)."""

from typing import Any

from futverso.core.config import Settings

HEARTBEAT_TASK = "futverso.system.heartbeat"
SYNC_TASK = "futverso.ingestion.sync_scope"


def build_beat_schedule(settings: Settings) -> dict[str, dict[str, Any]]:
    """Return the beat schedule.

    The only entry is a low-frequency heartbeat that proves the beat -> broker -> worker
    path works. ``expires`` drops heartbeats that were queued while no worker was running
    instead of letting a backlog build up.
    """
    interval = settings.WORKER_HEARTBEAT_SECONDS
    return {
        "system-heartbeat": {
            "task": HEARTBEAT_TASK,
            "schedule": interval,
            "options": {"expires": interval},
        }
    }
