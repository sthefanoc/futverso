import io
import json
from datetime import datetime

import pytest

from futverso.core.logging import configure_logging
from futverso.workers.celery_app import create_celery_app
from futverso.workers.tasks import heartbeat, ping, validate_echo
from tests.conftest import SettingsFactory


@pytest.fixture(autouse=True)
def _celery_app(make_settings: SettingsFactory) -> None:
    # Eager apply() never touches the broker; the app only provides configuration.
    create_celery_app(make_settings())


def test_ping_returns_pong_with_task_id_and_utc_time() -> None:
    result = ping.apply(kwargs={"echo": "smoke"}, task_id="t-1").get()
    assert result["pong"] is True
    assert result["echo"] == "smoke"
    assert result["task_id"] == "t-1"
    worker_time = datetime.fromisoformat(str(result["worker_time"]))
    assert worker_time.utcoffset() is not None
    assert worker_time.utcoffset().total_seconds() == 0  # pyright: ignore[reportOptionalMemberAccess]


def test_ping_without_echo() -> None:
    assert ping.apply().get()["echo"] is None


def test_ping_is_idempotent() -> None:
    first = ping.apply(kwargs={"echo": "a.b-c_1"}).get()
    second = ping.apply(kwargs={"echo": "a.b-c_1"}).get()
    ignored = {"task_id", "worker_time"}
    assert {k: v for k, v in first.items() if k not in ignored} == {
        k: v for k, v in second.items() if k not in ignored
    }


@pytest.mark.parametrize("echo", ["", "x" * 65, "has space", "semi;colon", "ünicode", 7])
def test_ping_rejects_invalid_echo(echo: object) -> None:
    outcome = ping.apply(kwargs={"echo": echo})
    assert outcome.failed()
    assert isinstance(outcome.result, ValueError)
    # Fixed message: the rejected value is never echoed back.
    assert str(outcome.result) == "echo must be 1-64 characters from [A-Za-z0-9._-]"


def test_validate_echo_accepts_none_and_safe_tokens() -> None:
    assert validate_echo(None) is None
    assert validate_echo("x" * 64) == "x" * 64


@pytest.mark.usefixtures("restore_root_logger")
def test_heartbeat_logs_one_line_with_task_context() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    assert heartbeat.apply(task_id="hb-1").get() is None
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    beats = [line for line in lines if line["message"] == "worker heartbeat"]
    assert len(beats) == 1
    assert beats[0]["task_id"] == "hb-1"
    assert beats[0]["task_name"] == "futverso.system.heartbeat"
    assert beats[0]["logger"] == "futverso.workers"
