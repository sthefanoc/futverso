"""Celery round trips against a real Redis broker with an in-process worker.

Each test uses a unique queue so it never races a worker started by Docker Compose, and
deletes only the keys it created.
"""

import io
import json
import uuid
from collections.abc import Iterator

import pytest
import redis
from celery import Celery
from celery.contrib.testing.worker import start_worker
from pydantic import SecretStr

from futverso.cli import ingest_job, worker_smoke
from futverso.core.config import get_settings
from futverso.workers.celery_app import RESULT_EXPIRES, create_celery_app
from futverso.workers.tasks import PING_TASK
from tests.conftest import SettingsFactory
from tests.integration.ingestion.builders import FIXTURES, LEAGUE, SLUG
from tests.integration.ingestion.test_scheduled_sync import _source  # pyright: ignore[reportPrivateUsage]

RESULT_KEY_PREFIX = "celery-task-meta-"


@pytest.fixture
def redis_client(redis_url: str) -> Iterator[redis.Redis]:
    client = redis.Redis.from_url(redis_url)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def worker_app(
    redis_url: str,
    redis_client: redis.Redis,
    make_settings: SettingsFactory,
    restore_root_logger: None,  # start_worker sends setup_logging, which reconfigures the root
) -> Iterator[Celery]:
    queue = f"futverso-test-{uuid.uuid4().hex[:12]}"
    app = create_celery_app(make_settings(REDIS_URL=SecretStr(redis_url)))
    app.conf.task_default_queue = queue
    app.loader.import_default_modules()
    try:
        with start_worker(
            app,
            pool="solo",
            concurrency=1,
            perform_ping_check=False,
            loglevel="WARNING",
            shutdown_timeout=10.0,
        ):
            yield app
    finally:
        stale = [key for key in redis_client.scan_iter(match=f"*{queue}*")]  # pyright: ignore[reportUnknownVariableType]
        if stale:
            redis_client.delete(*stale)  # pyright: ignore[reportUnknownArgumentType]
        app.close()


def test_ping_round_trip_through_redis(worker_app: Celery, redis_client: redis.Redis) -> None:
    result = worker_app.send_task(PING_TASK, kwargs={"echo": "it"})
    try:
        payload = result.get(timeout=10)
        assert payload["pong"] is True
        assert payload["echo"] == "it"
        assert payload["task_id"] == result.id
        ttl = redis_client.ttl(f"{RESULT_KEY_PREFIX}{result.id}")
        assert 0 < int(ttl) <= RESULT_EXPIRES  # pyright: ignore[reportArgumentType]
    finally:
        result.forget()
    assert not redis_client.exists(f"{RESULT_KEY_PREFIX}{result.id}")


def test_task_error_is_returned_to_the_caller(worker_app: Celery) -> None:
    result = worker_app.send_task(PING_TASK, kwargs={"echo": "not valid!"})
    try:
        with pytest.raises(ValueError, match="echo must be"):
            result.get(timeout=10)
    finally:
        result.forget()


def test_smoke_cli_round_trip(worker_app: Celery, redis_client: redis.Redis) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = worker_smoke.main(
        ["--timeout", "10", "--echo", "cli"], app_factory=lambda: worker_app, stdout=out, stderr=err
    )
    assert code == 0, err.getvalue()
    payload = json.loads(out.getvalue())
    assert payload["round_trip_ms"] > 0
    # forget() removed the result.
    assert not redis_client.exists(f"{RESULT_KEY_PREFIX}{payload['task_id']}")


def test_ingest_job_round_trip_through_redis(
    worker_app: Celery,
    redis_client: redis.Redis,
    migrated_database_url: str,
    migrated_conninfo: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del migrated_conninfo  # requested for its truncate-after-test teardown
    monkeypatch.setenv("DATABASE_URL", migrated_database_url)
    monkeypatch.setenv("INGEST_FILES_DIR", str(FIXTURES))
    get_settings.cache_clear()
    _source(migrated_database_url)
    out, err = io.StringIO(), io.StringIO()
    argv = ["--source", SLUG, "--season-ref", "2033", "--file", LEAGUE.name, "--timeout", "60"]
    code = ingest_job.main(argv, app_factory=lambda: worker_app, stdout=out, stderr=err)
    assert code == 0, err.getvalue()
    payload = json.loads(out.getvalue())
    assert (payload["status"], payload["attempts"], payload["run"]["records_staged"]) == (
        "succeeded", 1, 30,
    )  # fmt: skip
    assert not redis_client.exists(f"{RESULT_KEY_PREFIX}{payload['task_id']}")
