"""``python -m futverso.cli.ingest_job`` without a broker (a fake Celery app)."""

import io
import json
from typing import Any

import pytest
from celery.exceptions import TimeoutError as ResultTimeoutError

from futverso.cli import ingest_job
from tests.unit.test_worker_smoke_cli import FakeApp, FakeResult

SCOPE = ["--source", "futverso-demo", "--season-ref", "2032", "--file", "feed-2032.csv"]
KWARGS = {"source": "futverso-demo", "season_ref": "2032", "file": "feed-2032.csv"}
DONE = {"task_id": "t-1", "job_id": "j-1", "status": "succeeded", "attempts": 1,
        "error_code": None, "run": {"records_staged": 0}, "reconciliation": None,
        "worker_time": "not printed"}  # fmt: skip


def _run(app: FakeApp, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = ingest_job.main(list(argv), app_factory=lambda: app, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_success_prints_the_outcome_and_forgets_the_result() -> None:
    result = FakeResult(DONE)
    app = FakeApp(result)
    code, out, _ = _run(app, *SCOPE, "--actor", "cli:ops", "--timeout", "7")
    assert code == 0
    payload = json.loads(out)
    assert {key: payload[key] for key in ingest_job.FIELDS} == {
        key: DONE[key] for key in ingest_job.FIELDS
    }
    assert payload["round_trip_ms"] >= 0
    assert "worker_time" not in payload
    assert app.sent == [("futverso.ingestion.sync_scope", {**KWARGS, "actor": "cli:ops"})]
    assert (result.timeout, result.forgotten) == (7, True)


@pytest.mark.parametrize(("status", "expected"), [("skipped", 0), ("dead", 1), ("rejected", 1)])
def test_the_exit_code_follows_the_status(status: str, expected: int) -> None:
    code, out, _ = _run(FakeApp(FakeResult({**DONE, "status": status})), *SCOPE)
    assert code == expected
    assert json.loads(out)["status"] == status


def test_the_default_actor_is_left_to_the_task() -> None:
    app = FakeApp(FakeResult(DONE))
    _run(app, *SCOPE)
    assert app.sent[0][1]["actor"] is None


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (ResultTimeoutError("late"), "no result within 120 s"),
        (RuntimeError("redis://:hunter2@broker"), "task error (RuntimeError)"),
        (["not", "a", "dict"], "unexpected result payload"),
    ],
)
def test_failures_report_a_fixed_message(outcome: Any, message: str) -> None:
    result = FakeResult(outcome)
    code, out, err = _run(FakeApp(result), *SCOPE)
    assert (code, out) == (1, "")
    assert message in err
    assert "hunter2" not in err
    assert result.forgotten


def test_a_publish_error_reports_the_type_only() -> None:
    code, _, err = _run(FakeApp(error=ConnectionError("redis://:hunter2@broker")), *SCOPE)
    assert code == 1
    assert "could not publish the task (ConnectionError)" in err
    assert "hunter2" not in err


@pytest.mark.parametrize(
    "argv",
    [
        [],
        SCOPE[:4],
        [*SCOPE[:5], "../etc/passwd.csv"],
        [*SCOPE[:5], "feed.txt"],
        ["--source", "Bad_Slug", *SCOPE[2:]],
        [*SCOPE, "--actor", "Not A Handle"],
        [*SCOPE, "--timeout", "0"],
        [*SCOPE, "--timeout", "soon"],
    ],
)
def test_bad_usage_exits_two(argv: list[str]) -> None:
    app = FakeApp(FakeResult(DONE))
    code, out, err = _run(app, *argv)
    assert (code, out, app.sent) == (2, "", [])
    assert "passwd" not in err


def test_help_exits_zero() -> None:
    assert _run(FakeApp(FakeResult(DONE)), "--help")[0] == 0


def test_the_default_app_is_the_configured_celery_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/d")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/3")
    app: Any = ingest_job._default_app()  # pyright: ignore[reportPrivateUsage]
    assert app.conf.broker_url == "redis://127.0.0.1:1/3"
