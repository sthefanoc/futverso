import io
import json
from typing import Any

import pytest
from celery.exceptions import TimeoutError as ResultTimeoutError

from futverso.cli import worker_smoke


class FakeResult:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.forgotten = False
        self.timeout: float | None = None

    def get(self, timeout: float, propagate: bool) -> Any:
        self.timeout = timeout
        assert propagate is True
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    def forget(self) -> None:
        self.forgotten = True


class FakeApp:
    def __init__(self, result: FakeResult | None = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def send_task(self, name: str, *, kwargs: dict[str, Any]) -> FakeResult:
        self.sent.append((name, kwargs))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def _run(app: FakeApp, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = worker_smoke.main(list(argv), app_factory=lambda: app, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_success_prints_one_json_line_and_forgets_result() -> None:
    result = FakeResult({"pong": True, "echo": "it", "task_id": "t", "worker_time": "now"})
    app = FakeApp(result)
    code, out, _ = _run(app, "--echo", "it", "--timeout", "5")
    assert code == 0
    payload = json.loads(out)
    assert payload["task_id"] == "t"
    assert payload["worker_time"] == "now"
    assert payload["round_trip_ms"] >= 0
    assert app.sent == [("futverso.system.ping", {"echo": "it"})]
    assert result.timeout == 5
    assert result.forgotten


def test_timeout_exits_1_with_hint() -> None:
    result = FakeResult(ResultTimeoutError("late"))
    code, out, err = _run(FakeApp(result), "--timeout", "2")
    assert code == 1
    assert out == ""
    assert "no result within 2 s" in err
    assert result.forgotten


def test_task_error_reports_type_only() -> None:
    result = FakeResult(ValueError("redis://:pw@host:6379/0"))
    code, _, err = _run(FakeApp(result))
    assert code == 1
    assert "ValueError" in err
    assert "redis://" not in err
    assert result.forgotten


def test_publish_error_reports_type_only() -> None:
    code, _, err = _run(FakeApp(error=ConnectionError("redis://:pw@host:6379/0")))
    assert code == 1
    assert "ConnectionError" in err
    assert "pw@" not in err


def test_unexpected_payload_fails() -> None:
    code, _, err = _run(FakeApp(FakeResult({"pong": True, "echo": "other"})))
    assert code == 1
    assert "unexpected result payload" in err


@pytest.mark.parametrize("argv", [["--timeout", "0"], ["--echo", "bad value"], ["--nope"]])
def test_bad_usage_exits_2(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    app = FakeApp(FakeResult({}))
    assert worker_smoke.main(argv, app_factory=lambda: app) == 2
    assert app.sent == []
    capsys.readouterr()


def test_help_exits_0(capsys: pytest.CaptureFixture[str]) -> None:
    assert worker_smoke.main(["--help"], app_factory=lambda: FakeApp()) == 0
    assert "worker_smoke" in capsys.readouterr().out
