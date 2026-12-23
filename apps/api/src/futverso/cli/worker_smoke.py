"""Worker smoke check: send ``futverso.system.ping`` and wait for the result.

Usage::

    python -m futverso.cli.worker_smoke [--timeout 30] [--echo smoke]

Exit codes: 0 on success, 1 on timeout or failure, 2 on bad usage. The output never
contains the broker URL: failures report only the error type and a fixed message.
"""

import argparse
import contextlib
import json
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol, TextIO

from celery.exceptions import TimeoutError as ResultTimeoutError

from futverso.workers.tasks import PING_TASK, validate_echo


class _Result(Protocol):
    def get(self, timeout: float, propagate: bool) -> Any: ...
    def forget(self) -> None: ...


class _App(Protocol):
    def send_task(self, name: str, *, kwargs: dict[str, Any]) -> _Result: ...


def _default_app() -> _App:
    from futverso.workers.celery_app import create_celery_app

    return create_celery_app()


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        msg = "must be greater than zero"
        raise argparse.ArgumentTypeError(msg)
    return value


def _echo(raw: str) -> str:
    try:
        validated = validate_echo(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    assert validated is not None  # noqa: S101  # raw is a str, so validate_echo returns it
    return validated


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m futverso.cli.worker_smoke",
        description="Send futverso.system.ping to a running worker and wait for the result.",
    )
    parser.add_argument("--timeout", type=_positive_float, default=30.0, help="seconds")
    parser.add_argument("--echo", type=_echo, default="smoke", help="token echoed back")
    return parser.parse_args(argv)


def _fail(stderr: TextIO, message: str) -> int:
    print(f"worker smoke failed: {message}", file=stderr)
    return 1


def main(
    argv: Sequence[str] | None = None,
    *,
    app_factory: Callable[[], _App] = _default_app,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the smoke check and return the process exit code."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    try:
        args = _parse(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    started = time.perf_counter()
    try:
        result = app_factory().send_task(PING_TASK, kwargs={"echo": args.echo})
    except Exception as exc:  # report the type only: messages may hold the URL
        return _fail(err, f"could not publish the task ({type(exc).__name__})")

    try:
        payload: Any = result.get(timeout=args.timeout, propagate=True)
    except ResultTimeoutError:
        return _fail(err, f"no result within {args.timeout:g} s (is the worker running?)")
    except Exception as exc:  # task errors, broker errors: report the type only
        return _fail(err, f"task error ({type(exc).__name__})")
    finally:
        with contextlib.suppress(Exception):  # best effort: results also expire
            result.forget()

    round_trip_ms = round((time.perf_counter() - started) * 1000, 2)
    if (
        not isinstance(payload, dict)
        or payload.get("pong") is not True  # pyright: ignore[reportUnknownMemberType]
        or payload.get("echo") != args.echo  # pyright: ignore[reportUnknownMemberType]
    ):
        return _fail(err, "unexpected result payload")
    print(
        json.dumps(
            {
                "task_id": payload.get("task_id"),  # pyright: ignore[reportUnknownMemberType]
                "worker_time": payload.get("worker_time"),  # pyright: ignore[reportUnknownMemberType]
                "round_trip_ms": round_trip_ms,
            }
        ),
        file=out,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
