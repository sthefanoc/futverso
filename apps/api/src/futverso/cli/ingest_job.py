"""Trigger one scheduled ingestion sync on a running worker and wait for its outcome.

Usage::

    python -m futverso.cli.ingest_job --source SLUG --season-ref REF --file FEED \\
        [--actor HANDLE] [--timeout 120]

Sends ``futverso.ingestion.sync_scope`` through the broker (ADR-027), exactly what a beat
entry sends, and prints one JSON object: the task and job ids, the status, the attempts,
the error code, and the run and reconciliation counters. Exit codes: 0 when the job
succeeded or was skipped (a run of the scope was in progress), 1 when it is dead, timed
out or failed, 2 on bad usage. The output never contains the broker URL or the feed path:
failures report only the error type and a fixed message.
"""

import argparse
import contextlib
import json
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol, TextIO

from celery.exceptions import TimeoutError as ResultTimeoutError
from pydantic import ValidationError

from futverso.core.config import ScheduledScope
from futverso.core.jobs import ACTOR
from futverso.workers.scheduler import SYNC_TASK

PROG = "python -m futverso.cli.ingest_job"
OK_STATUSES = frozenset({"succeeded", "skipped"})
FIELDS = ("task_id", "job_id", "status", "attempts", "error_code", "run", "reconciliation")


class _Result(Protocol):
    def get(self, timeout: float, propagate: bool) -> Any: ...
    def forget(self) -> None: ...


class _App(Protocol):
    def send_task(self, name: str, *, kwargs: dict[str, Any]) -> _Result: ...


def _default_app() -> _App:
    from futverso.workers.celery_app import create_celery_app

    return create_celery_app()


def _positive_float(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if not value > 0:
        msg = "must be greater than zero"
        raise argparse.ArgumentTypeError(msg)
    return value


def _actor(raw: str) -> str:
    if ACTOR.fullmatch(raw) is None:
        msg = "not a valid actor handle (lowercase, e.g. cli:alice)"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _parse(argv: Sequence[str] | None) -> tuple[ScheduledScope, str | None, float]:
    parser = argparse.ArgumentParser(
        prog=PROG, description="Run one scheduled ingestion sync on a worker and wait for it."
    )
    parser.add_argument("--source", required=True, help="the synthetic source's slug")
    parser.add_argument("--season-ref", required=True, help="the source's season reference")
    parser.add_argument("--file", required=True, help="a .csv name inside INGEST_FILES_DIR")
    parser.add_argument("--actor", type=_actor, help="default: worker:ingest-schedule")
    parser.add_argument("--timeout", type=_positive_float, default=120.0, help="seconds")
    args = parser.parse_args(argv)
    try:
        scope = ScheduledScope(source=args.source, season_ref=args.season_ref, file=args.file)
    except ValidationError:
        parser.error("--source, --season-ref or --file is invalid (slug, reference, .csv name)")
    return scope, args.actor, args.timeout


def _fail(stderr: TextIO, message: str) -> int:
    print(f"ingestion job failed: {message}", file=stderr)
    return 1


def main(
    argv: Sequence[str] | None = None,
    *,
    app_factory: Callable[[], _App] = _default_app,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Trigger the job, print its outcome and return the process exit code."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    try:
        scope, actor, timeout = _parse(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    started = time.perf_counter()
    try:
        result = app_factory().send_task(SYNC_TASK, kwargs={**scope.model_dump(), "actor": actor})
    except Exception as exc:  # report the type only: messages may hold the URL
        return _fail(err, f"could not publish the task ({type(exc).__name__})")
    try:
        payload: Any = result.get(timeout=timeout, propagate=True)
    except ResultTimeoutError:
        return _fail(err, f"no result within {timeout:g} s (is the worker running?)")
    except Exception as exc:  # task errors, broker errors: report the type only
        return _fail(err, f"task error ({type(exc).__name__})")
    finally:
        with contextlib.suppress(Exception):  # best effort: results also expire
            result.forget()

    if not isinstance(payload, dict) or not isinstance(payload.get("status"), str):  # pyright: ignore[reportUnknownMemberType]
        return _fail(err, "unexpected result payload")
    body: dict[str, Any] = {field: payload.get(field) for field in FIELDS}  # pyright: ignore[reportUnknownMemberType]
    body["round_trip_ms"] = round((time.perf_counter() - started) * 1000, 2)
    print(json.dumps(body), file=out)
    return 0 if body["status"] in OK_STATUSES else 1


if __name__ == "__main__":
    raise SystemExit(main())
