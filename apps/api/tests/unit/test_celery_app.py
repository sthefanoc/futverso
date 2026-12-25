import importlib
import subprocess
import sys

import pytest
from pydantic import SecretStr, ValidationError

import futverso.workers.celery_app as celery_module
from futverso.workers.celery_app import (
    TASK_SOFT_TIME_LIMIT,
    TASK_TIME_LIMIT,
    VISIBILITY_TIMEOUT,
    create_celery_app,
)
from futverso.workers.scheduler import HEARTBEAT_TASK, SYNC_TASK, build_beat_schedule
from tests.conftest import SettingsFactory

REDIS_PASSWORD = "r3dis-s3cret"  # noqa: S105 - fake credential used to prove redaction
REDIS_URL = f"redis://:{REDIS_PASSWORD}@127.0.0.1:1/0"


def test_factory_configures_json_at_least_once_delivery(make_settings: SettingsFactory) -> None:
    app = create_celery_app(make_settings(REDIS_URL=SecretStr(REDIS_URL)))
    conf = app.conf
    assert conf.broker_url == REDIS_URL
    assert conf.result_backend == REDIS_URL
    assert conf.task_serializer == "json"
    assert conf.result_serializer == "json"
    assert list(conf.accept_content) == ["json"]
    assert list(conf.result_accept_content) == ["json"]
    assert "pickle" not in conf.accept_content
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_time_limit == TASK_TIME_LIMIT
    assert conf.task_soft_time_limit == TASK_SOFT_TIME_LIMIT
    assert TASK_SOFT_TIME_LIMIT < TASK_TIME_LIMIT
    assert conf.broker_transport_options["visibility_timeout"] == VISIBILITY_TIMEOUT
    assert VISIBILITY_TIMEOUT > TASK_TIME_LIMIT
    assert conf.result_expires == 3600
    assert conf.timezone == "UTC"
    assert conf.enable_utc is True
    assert conf.worker_hijack_root_logger is False
    assert conf.broker_connection_retry_on_startup is True
    assert conf.worker_cancel_long_running_tasks_on_connection_loss is True
    assert conf.task_default_queue == "default"


def test_censored_configuration_hides_redis_password(make_settings: SettingsFactory) -> None:
    app = create_celery_app(make_settings(REDIS_URL=SecretStr(REDIS_URL)))
    rendered = app.conf.humanize(with_defaults=False, censored=True)
    assert "broker_url" in rendered
    assert REDIS_PASSWORD not in rendered


def test_settings_repr_hides_redis_password(make_settings: SettingsFactory) -> None:
    assert REDIS_PASSWORD not in repr(make_settings(REDIS_URL=SecretStr(REDIS_URL)))


def test_factory_registers_system_tasks(make_settings: SettingsFactory) -> None:
    app = create_celery_app(make_settings())
    app.loader.import_default_modules()
    assert {"futverso.system.ping", "futverso.system.heartbeat", SYNC_TASK} <= set(app.tasks.keys())


def test_beat_schedule_uses_heartbeat_interval(make_settings: SettingsFactory) -> None:
    settings = make_settings(WORKER_HEARTBEAT_SECONDS=42)
    assert build_beat_schedule(settings) == {
        "system-heartbeat": {
            "task": HEARTBEAT_TASK,
            "schedule": 42,
            "options": {"expires": 42},
        }
    }
    assert create_celery_app(settings).conf.beat_schedule == build_beat_schedule(settings)


SCOPES = [
    {"source": "futverso-demo", "season_ref": "2032", "file": "futverso-demo-feed-2032.csv"},
    {"source": "futverso-demo", "season_ref": "2033", "file": "futverso-demo-feed-2033.csv"},
]


def test_ingestion_scopes_are_not_scheduled_unless_enabled(make_settings: SettingsFactory) -> None:
    settings = make_settings(INGEST_SYNC_SCOPES=SCOPES)
    assert set(build_beat_schedule(settings)) == {"system-heartbeat"}


def test_each_enabled_scope_gets_one_entry(make_settings: SettingsFactory) -> None:
    settings = make_settings(
        INGEST_SCHEDULE_ENABLED=True, INGEST_SYNC_SCOPES=SCOPES, INGEST_SYNC_INTERVAL_SECONDS=600
    )
    schedule = build_beat_schedule(settings)
    assert set(schedule) == {
        "system-heartbeat",
        "ingest-sync:futverso-demo:2032",
        "ingest-sync:futverso-demo:2033",
    }
    assert schedule["ingest-sync:futverso-demo:2033"] == {
        "task": SYNC_TASK,
        "schedule": 600,
        "kwargs": SCOPES[1],
        "options": {"expires": 600},
    }


def test_heartbeat_interval_defaults_and_bounds(make_settings: SettingsFactory) -> None:
    assert make_settings().WORKER_HEARTBEAT_SECONDS == 300
    with pytest.raises(ValidationError):
        make_settings(WORKER_HEARTBEAT_SECONDS=4)
    with pytest.raises(ValidationError):
        make_settings(WORKER_HEARTBEAT_SECONDS=86401)


def test_module_import_does_not_read_environment() -> None:
    # DATABASE_URL is unset by the autouse fixture: importing must not build Settings.
    importlib.reload(celery_module)
    with pytest.raises(AttributeError, match="no attribute 'missing'"):
        _ = celery_module.missing


def test_lazy_app_is_created_once_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/d")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/3")
    monkeypatch.setattr(celery_module, "_app", None)
    first = celery_module.app
    assert first is celery_module.app
    assert first.conf.broker_url == "redis://127.0.0.1:1/3"


def test_api_process_never_imports_celery_or_redis() -> None:
    code = (
        "import sys\n"
        "from futverso.main import create_app\n"
        "import futverso.api.health\n"
        "leaked = sorted(m for m in ('celery', 'kombu', 'redis', 'futverso.workers') "
        "if m in sys.modules)\n"
        "print(','.join(leaked))\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and code
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""


def test_banner_uris_mask_redis_password(make_settings: SettingsFactory) -> None:
    # The worker banner prints these URIs (transport and results) at startup.
    app = create_celery_app(make_settings(REDIS_URL=SecretStr(REDIS_URL)))
    assert REDIS_PASSWORD not in app.backend.as_uri()
    assert REDIS_PASSWORD not in app.connection_for_write().as_uri()
