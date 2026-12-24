"""The coverage report of the seeded demo seasons (task 03.5a, ADR-026). Fictional data only."""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest
from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import NotFoundError
from futverso.modules.catalog.models import Season
from futverso.modules.coverage.service import season_coverage
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import LicenceStatus, Source
from futverso.seed.demo import seed_demo


@contextmanager
def statements() -> Iterator[list[str]]:
    seen: list[str] = []

    def count(*args: Any) -> None:
        seen.append(args[2])

    event.listen(Engine, "before_cursor_execute", count)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", count)


async def _seasons(session: AsyncSession) -> dict[str, uuid.UUID]:
    await seed_demo(session, app_env="test")
    rows = await session.execute(select(Season.label, Season.id))
    return {label: season_id for label, season_id in rows}


async def test_an_unknown_season_is_not_found(session: AsyncSession) -> None:
    with pytest.raises(NotFoundError):
        await season_coverage(session, uuid.uuid4())


async def test_the_seeded_seasons(session: AsyncSession) -> None:
    seasons = await _seasons(session)
    first = (await season_coverage(session, seasons["2031"])).as_dict()
    assert (first["status"], first["ready_for_certification"]) == ("partial", True)
    assert [r["code"] for r in first["reasons"]] == ["NOT_CERTIFIED"]
    assert first["features"]["fixtures"] == {
        "expected_count": 380,
        "observed_count": 380,
        "status": "complete",
    }
    assert first["features"]["scores"]["observed_count"] == 380
    assert first["features"]["cards"] == {"required": False, "status": "not_collected"}
    assert first["data_version"] == 6
    [source] = first["sources"]
    assert (source["source"], source["fixtures_observed"], source["scores_observed"]) == (
        "futverso-demo",
        380,
        380,
    )
    assert first["stages"][0]["expected_rounds"] == first["stages"][0]["rounds"] == 38
    assert first["ingestion"]["scopes"] == []

    second = (await season_coverage(session, seasons["2032"])).as_dict()
    assert (second["status"], second["ready_for_certification"]) == ("partial", True)
    assert [(s["slug"], s["fixtures"]["observed_count"]) for s in second["stages"]] == [
        ("pontos-corridos", 552),
        ("playoff", 2),
    ]
    assert second["features"]["scores"]["observed_count"] == 554  # the awarded match counts
    assert second["data_version"] == 12

    third = (await season_coverage(session, seasons["2033"])).as_dict()
    assert (third["status"], third["ready_for_certification"]) == ("partial", False)
    assert [(r["code"], r["count"]) for r in third["reasons"]] == [
        ("SEASON_NOT_COMPLETED", None),
        ("FIXTURES_INCOMPLETE", 380),
        ("SCORES_INCOMPLETE", 380),
        ("NOT_CERTIFIED", None),
    ]
    assert (third["data_version"], third["sources"]) == (0, [])

    # The same data gives the same checksum; the report carries no source payload.
    again = (await season_coverage(session, seasons["2031"])).as_dict()
    assert again["report_checksum"] == first["report_checksum"]
    assert len(first["report_checksum"]) == 64
    assert "payload" not in str(first)


async def test_a_rejected_source_blocks_the_season(session: AsyncSession) -> None:
    seasons = await _seasons(session)
    before = (await season_coverage(session, seasons["2031"])).as_dict()
    source = await session.scalar(select(Source).where(Source.slug == "futverso-demo"))
    assert source is not None
    await provenance.review_source_terms(
        session, source_id=source.id, status=LicenceStatus.REJECTED, reviewed_by="cli:ops",
        reviewed_on=date(2031, 12, 1),
    )  # fmt: skip
    after = (await season_coverage(session, seasons["2031"])).as_dict()
    assert (after["status"], after["ready_for_certification"]) == ("blocked", False)
    assert [(r["code"], r["severity"], r["count"]) for r in after["reasons"]] == [
        ("SOURCE_NOT_APPROVED", "blocking", 1),
        ("NOT_CERTIFIED", "info", None),
    ]
    assert after["sources"][0]["licence_status"] == "rejected"
    assert after["data_version"] == before["data_version"]
    assert after["report_checksum"] != before["report_checksum"]


async def test_statement_count_and_timing(session: AsyncSession) -> None:
    seasons = await _seasons(session)
    counts: dict[str, int] = {}
    timings: dict[str, float] = {}
    for label in ("2031", "2032"):
        await season_coverage(session, seasons[label])  # warm up
        with statements() as seen:
            started = time.perf_counter()
            await season_coverage(session, seasons[label])
            timings[label] = (time.perf_counter() - started) * 1000
        counts[label] = len(seen)
    print(f"\nstatements {counts}, ms {timings}")  # recorded in the PR
    assert counts["2031"] == counts["2032"] <= 20
    assert timings["2032"] < 300
