"""``ingest backfill`` of openfootball through the admin CLI (ADR-031), against PostgreSQL.

The ``cli.ingest.http_transport`` seam serves the recorded excerpt as ``text/plain``
(``MockTransport``, no socket) and records every URL; the source is registered and
reviewed through the ``source`` commands with ``.example`` URLs (a test double)."""

import io
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli import admin, ingest
from futverso.core.config import Settings
from tests.integration.ingestion.builders import counts, feed_source

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ingestion" / "openfootball"
PIN = "d2e7f3a19cc33c927bc094a6206e6251475cfa20"
PREFIX = f"https://raw.githubusercontent.com/openfootball/football.json/{PIN}/"
SLUG = "openfootball-football-json"
ACTOR = ["--actor", "cli:ops"]
BACKFILL = ["ingest", "backfill", "--source", SLUG, "--http", "--pin", PIN, *ACTOR]
SEASON = ["--season-ref", "2025/br.1"]

type Cli = Callable[..., Awaitable[tuple[int, dict[str, Any]]]]


class Served(httpx.MockTransport):
    """The excerpt as ``text/plain; charset=utf-8``; ``urls`` lists every request."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        body = (FIXTURES / "2025-br.1-excerpt.json").read_bytes()

        def handler(request: httpx.Request) -> httpx.Response:
            self.urls.append(str(request.url))
            plain = {"Content-Type": "text/plain; charset=utf-8"}
            return httpx.Response(200, content=body, headers=plain)

        super().__init__(handler)


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Served:
    transport = Served()
    monkeypatch.setattr(ingest, "http_transport", lambda: transport)
    return transport


@pytest.fixture
def cli(migrated_database_url: str) -> Cli:
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(migrated_database_url))

    async def run(*argv: str) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        code = await admin.run(
            admin.parse_args(argv), stdout=out, settings_factory=lambda: settings
        )
        return code, json.loads(out.getvalue())

    return run


async def register(cli: Cli, *, approve: bool = True) -> None:
    code, _ = await cli(
        "source", "register", "--slug", SLUG, "--name", "openfootball (test double)",
        "--kind", "dataset", "--homepage-url", "https://football-json.example/",
        "--terms-url", "https://football-json.example/licence", *ACTOR,
    )  # fmt: skip
    assert code == 0
    if approve:
        await register_review(cli)


async def test_one_request_per_season_then_fetch_too_soon(
    cli: Cli, served: Served, session: AsyncSession
) -> None:
    await register(cli)
    code, body = await cli(*BACKFILL, *SEASON)
    result = body["result"]
    assert code == 0
    assert (result["provider"], result["pin"], result["requests"], result["complete"]) == (
        "openfootball", PIN, 1, True,
    )  # fmt: skip
    (season,) = result["seasons"]
    assert (season["season_ref"], season["action"], season["run"]["records_staged"]) == (
        "2025/br.1", "synced", 8,
    )  # fmt: skip
    assert season["reconciliation"]["outcomes"]["unresolved"] == 8
    assert served.urls == [f"{PREFIX}2025/br.1.json"]

    for again in (SEASON, ["--competition-ref", "br.1"]):
        code, body = await cli(*BACKFILL, *again)
        assert (code, body["error"]["code"], body["requests"], body["pin"]) == (
            1, "FETCH_TOO_SOON", 0, PIN,
        )  # fmt: skip
        assert PIN not in body["error"]["detail"]
    code, body = await cli(*BACKFILL, *SEASON, "--resume")  # done: skipped, no request
    assert (code, body["result"]["seasons"][0]["action"], body["result"]["requests"]) == (
        0, "skipped", 0,
    )  # fmt: skip
    assert len(served.urls) == 1  # every request stayed under the pinned prefix
    assert all(url.startswith(PREFIX) for url in served.urls)
    assert (await counts(session))["runs"] == 1


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([*BACKFILL, *SEASON, "--dry-run"], "DRY_RUN_FETCH_REFUSED"),
        ([*BACKFILL, "--season-ref", "2024/br.1"], "SEASON_NOT_OFFERED"),
        ([*BACKFILL, "--competition-ref", "en.1"], "SEASON_NOT_OFFERED"),
        (
            ["ingest", "backfill", "--source", SLUG, "--file", "x.csv", "--pin", PIN,
             *SEASON, *ACTOR],
            "FILE_NOT_ALLOWED",
        ),
        (
            ["ingest", "backfill", "--source", "futverso-synthetic-feed", "--http",
             "--pin", PIN, *SEASON, *ACTOR],
            "PIN_NOT_APPLICABLE",
        ),
    ],
)  # fmt: skip
async def test_refusals_before_any_connection(
    cli: Cli, served: Served, argv: list[str], code: str
) -> None:
    exit_code, body = await cli(*argv)
    assert (exit_code, body["error"]["code"], served.urls) == (1, code, [])


async def test_the_source_gate_runs_before_any_request(
    cli: Cli, served: Served, session: AsyncSession
) -> None:
    code, body = await cli(*BACKFILL, *SEASON)
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_SOURCE")
    await register(cli, approve=False)
    code, body = await cli(*BACKFILL, *SEASON)
    assert (code, body["error"]["code"]) == (1, "SOURCE_USAGE_NOT_PERMITTED")
    await register_review(cli)
    code, body = await cli(
        "ingest", "sync", "futverso-demo-feed-2032.csv", "--source", SLUG, *SEASON, *ACTOR
    )
    assert (code, body["error"]["code"]) == (1, "PROVIDER_SOURCE_MISMATCH")
    assert served.urls == []
    assert (await counts(session))["runs"] == 0
    await feed_source(session)  # the fictional feed keeps its own path, without --pin
    code, body = await cli("ingest", "backfill", "--source", "futverso-synthetic-feed",
                           "--file", "futverso-demo-feed-2032.csv", "--season-ref", "2032",
                           *ACTOR)  # fmt: skip
    assert (code, body["result"]["provider"], "pin" in body["result"]) == (0, "csv", False)


async def register_review(cli: Cli) -> None:
    code, _ = await cli(
        "source", "review", "--source", SLUG, "--status", "approved", "--uses", "all",
        "--note", "CC0 1.0 (test double).", "--reviewed-on", "2026-12-25", *ACTOR,
    )  # fmt: skip
    assert code == 0


@pytest.mark.parametrize("pin", [[], ["--pin", PIN[:12]], ["--pin", PIN.upper()]])
def test_a_real_source_needs_a_full_pin(pin: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["ingest", "backfill", "--source", SLUG, "--http", *pin, *SEASON, *ACTOR]
    with pytest.raises(SystemExit) as exit_info:
        admin.parse_args(argv)
    assert exit_info.value.code == 2
    assert "pin" in capsys.readouterr().err
