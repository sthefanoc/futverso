import io
import json
import logging

import pytest

from futverso.core.logging import JsonFormatter, configure_logging
from futverso.core.request_id import bind_request_id


def _record(message: str = "hello", **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("futverso.test", logging.INFO, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_formatter_outputs_single_line_json() -> None:
    line = JsonFormatter().format(_record("multi\nline", method="GET", status_code=200))
    assert "\n" not in line
    payload = json.loads(line)
    assert payload["message"] == "multi\nline"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "futverso.test"
    assert payload["timestamp"].endswith("+00:00")
    assert payload["method"] == "GET"
    assert payload["status_code"] == 200
    assert payload["request_id"] is None


def test_formatter_includes_bound_request_id() -> None:
    with bind_request_id("req-1"):
        payload = json.loads(JsonFormatter().format(_record()))
    assert payload["request_id"] == "req-1"


def test_formatter_drops_non_whitelisted_extras() -> None:
    line = JsonFormatter().format(_record(database_url="postgresql://u:topsecret@h/d"))
    assert "topsecret" not in line
    assert "database_url" not in json.loads(line)


def test_formatter_keeps_job_fields() -> None:
    fields = {"job_id": "j", "job_key": "ingestion.sync:k", "attempt": 2, "error_code": "E",
              "run_id": "r", "records_staged": 1, "records_unchanged": 2, "records_rejected": 0,
              "retry_in_s": 30}  # fmt: skip
    payload = json.loads(JsonFormatter().format(_record(**fields, file_path="/srv/x.csv")))
    assert {key: payload[key] for key in fields} == fields
    assert "file_path" not in payload


def test_formatter_renders_exception() -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = logging.LogRecord(
            "x", logging.ERROR, __file__, 1, "failed", None, __import__("sys").exc_info()
        )
    payload = json.loads(JsonFormatter().format(record))
    assert "RuntimeError: boom" in payload["exception"]


@pytest.mark.usefixtures("restore_root_logger")
def test_configure_logging_is_idempotent_and_sets_level() -> None:
    stream = io.StringIO()
    configure_logging("WARNING", stream=stream)
    configure_logging("WARNING", stream=stream)
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_futverso_handler", False)]
    assert len(ours) == 1
    logging.getLogger("futverso.test").info("hidden")
    logging.getLogger("futverso.test").warning("shown")
    lines = stream.getvalue().splitlines()
    assert [json.loads(line)["message"] for line in lines] == ["shown"]
    assert logging.getLogger("uvicorn.error").propagate is True
    assert logging.getLogger("uvicorn.access").propagate is False


@pytest.mark.usefixtures("restore_root_logger")
def test_http_client_loggers_never_log_urls() -> None:
    configure_logging("DEBUG", stream=io.StringIO())
    for name in ("httpx", "httpcore"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
