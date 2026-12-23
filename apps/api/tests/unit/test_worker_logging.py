import io
import json
import logging

import pytest
from celery.signals import setup_logging

from futverso.core.logging import JsonFormatter, configure_logging, task_context_var
from futverso.workers.celery_app import create_celery_app
from futverso.workers.signals import TRACE_LOGGER
from futverso.workers.tasks import ping
from tests.conftest import SettingsFactory


def _record() -> logging.LogRecord:
    return logging.LogRecord("futverso.test", logging.INFO, __file__, 1, "msg", None, None)


def test_formatter_adds_task_context_only_when_bound() -> None:
    assert "task_id" not in json.loads(JsonFormatter().format(_record()))
    token = task_context_var.set(("tid-1", "futverso.system.ping"))
    try:
        payload = json.loads(JsonFormatter().format(_record()))
    finally:
        task_context_var.reset(token)
    assert payload["task_id"] == "tid-1"
    assert payload["task_name"] == "futverso.system.ping"


@pytest.mark.usefixtures("restore_root_logger")
def test_task_run_logs_completion_without_arguments_or_result(
    make_settings: SettingsFactory,
) -> None:
    create_celery_app(make_settings())
    stream = io.StringIO()
    configure_logging("DEBUG", stream=stream)
    # What the setup_logging receiver does in worker processes (tested below).
    logging.getLogger(TRACE_LOGGER).setLevel(logging.WARNING)
    ping.apply(kwargs={"echo": "argument-marker"}, task_id="tid-2")
    output = stream.getvalue()
    assert "argument-marker" not in output
    finished = [
        json.loads(line)
        for line in output.splitlines()
        if json.loads(line)["message"] == "task finished"
    ]
    assert len(finished) == 1
    assert finished[0]["task_id"] == "tid-2"
    assert finished[0]["task_state"] == "SUCCESS"
    assert finished[0]["duration_ms"] >= 0
    # The context is cleared once the task returns.
    assert task_context_var.get() is None


@pytest.mark.usefixtures("restore_root_logger")
def test_setup_logging_signal_installs_json_and_quiets_trace_logger(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/d")
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    create_celery_app(make_settings())
    logging.getLogger(TRACE_LOGGER).setLevel(logging.NOTSET)
    responses = setup_logging.send(
        sender=None, loglevel="INFO", logfile=None, format="", colorize=False
    )
    assert responses  # our receiver is connected, so Celery keeps its handlers off the root
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_futverso_handler", False)]
    assert len(ours) == 1
    assert isinstance(ours[0].formatter, JsonFormatter)
    assert logging.getLogger(TRACE_LOGGER).level == logging.WARNING
