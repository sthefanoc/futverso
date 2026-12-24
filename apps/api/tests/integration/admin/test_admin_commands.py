"""Admin CLI commands against PostgreSQL (fictional data only)."""

import io
import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.cli import admin
from futverso.core.config import Settings
from futverso.modules.catalog import service as catalog_service
from futverso.modules.catalog.models import CompetitionCategory, Ruleset, SeasonStatus, StageType
from futverso.modules.matches.models import DatasetRelease, PointAdjustment
from futverso.modules.provenance.models import ExternalMapping, SourceKind
from futverso.modules.provenance.service import SourceUses, register_source
from futverso.seed.demo import RULESET_DIR
from tests.fixtures.catalog import COUNTRY, group_config

COMPETITION = "liga-ficticia-demo"
RULES_2031 = RULESET_DIR / "liga-ficticia-demo-2031.json"


@pytest.fixture
def cli(migrated_database_url: str) -> Any:
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(migrated_database_url))

    async def run(*argv: str) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        code = await admin.run(
            admin.parse_args(argv), stdout=out, settings_factory=lambda: settings
        )
        return code, json.loads(out.getvalue())

    return run


async def _competition(session: AsyncSession) -> uuid.UUID:
    competition = await catalog_service.create_competition(
        session, slug=COMPETITION, name="Liga Fictícia (demo)", country_code=COUNTRY,
        category=CompetitionCategory.LEAGUE, level=1,
    )  # fmt: skip
    return competition.id


async def _count(session: AsyncSession, model: type[Any]) -> int:
    await session.rollback()  # a fresh snapshot
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_import_rules_is_idempotent(cli: Any, session: AsyncSession) -> None:
    await _competition(session)
    code, body = await cli("import-rules", str(RULES_2031), "--actor", "cli:test", "--dry-run")
    assert (code, body["result"]["created"], body["dry_run"]) == (0, True, True)
    assert await _count(session, Ruleset) == 0
    code, first = await cli("import-rules", str(RULES_2031), "--actor", "cli:test")
    assert (code, first["result"]["created"]) == (0, True)
    code, again = await cli("import-rules", str(RULES_2031), "--actor", "cli:test")
    assert (code, again["result"]["created"]) == (0, False)
    assert again["result"]["ruleset_id"] == first["result"]["ruleset_id"]
    assert await _count(session, Ruleset) == 1


async def test_import_rules_rejects_a_changed_version_and_unknown_competition(
    cli: Any, session: AsyncSession, tmp_path: Path
) -> None:
    code, body = await cli("import-rules", str(RULES_2031), "--actor", "cli:test")
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_COMPETITION")
    await _competition(session)
    await cli("import-rules", str(RULES_2031), "--actor", "cli:test")
    document = json.loads(RULES_2031.read_text(encoding="utf-8"))
    document["config"]["scoring"]["draw"] = 2
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(document), encoding="utf-8")
    code, body = await cli("import-rules", str(changed), "--actor", "cli:test")
    assert (code, body["error"]["code"]) == (1, "VERSION_CONFLICT")


async def _structure(session: AsyncSession, *, broken: bool = False) -> dict[str, uuid.UUID]:
    competition_id = await _competition(session)
    config = json.loads(RULES_2031.read_text(encoding="utf-8"))["config"]
    if broken:
        config = group_config("missing-stage")  # targets a stage that does not exist
    ruleset = await catalog_service.register_ruleset(
        session, competition_id=competition_id, version="2031", config=config,
        regulation_uri="https://regulations.example/demo.pdf", effective_from=date(2031, 1, 1),
    )  # fmt: skip
    season = await catalog_service.create_season(
        session, competition_id=competition_id, label="2031", ruleset_id=ruleset.id,
        status=SeasonStatus.IN_PROGRESS,
    )  # fmt: skip
    stage = await catalog_service.create_stage(
        session, season_id=season.id, slug="pontos-corridos", name="Pontos corridos",
        type=StageType.GROUP if broken else StageType.LEAGUE, sequence=1,
    )  # fmt: skip
    ids = {"season": season.id, "stage": stage.id}
    for slug in ("clube-um", "clube-dois"):
        club = await catalog_service.create_club(
            session, slug=slug, canonical_name=slug.title(), country_code=COUNTRY
        )
        participation = await catalog_service.create_participation(
            session, season_id=season.id, club_id=club.id
        )
        await catalog_service.add_stage_member(
            session, stage_id=stage.id, participation_id=participation.id,
            group_code="A" if broken else None,
        )  # fmt: skip
        ids[slug] = club.id
    await catalog_service.create_round(session, stage_id=stage.id, sequence=1, label="Rodada 1")
    return ids


ADJUST = (
    "add-adjustment", "--competition", COMPETITION, "--season", "2031",
    "--stage", "pontos-corridos", "--club", "clube-um", "--effective-on", "2031-05-01",
    "--actor", "cli:test",
)  # fmt: skip


async def test_add_amend_and_revoke_an_adjustment(cli: Any, session: AsyncSession) -> None:
    await _structure(session)
    code, dry = await cli(*ADJUST, "--points", "-3", "--reason", "Fictional", "--dry-run")
    assert (code, dry["result"]["dataset_version"]) == (0, 1)
    assert await _count(session, PointAdjustment) == 0
    new = (*ADJUST, "--points", "-3", "--reason", "Fictional", "--slot", "s1", "--round", "1")
    code, body = await cli(*new)
    assert (code, body["result"]["dataset_version"], body["result"]["no_op"]) == (0, 1, False)
    root = body["result"]["adjustment_ids"][0]
    code, again = await cli(*new)  # the same decision in the same slot
    assert (code, again["result"]["no_op"]) == (0, True)
    code, amended = await cli(
        "add-adjustment", "--amends", root, "--points", "-6", "--reason", "Appeal",
        "--effective-on", "2031-06-01", "--actor", "cli:test",
    )  # fmt: skip
    assert (code, amended["result"]["dataset_version"]) == (0, 2)
    code, revoked = await cli(
        "add-adjustment", "--revokes", amended["result"]["adjustment_ids"][0],
        "--reason", "Overturned", "--effective-on", "2031-07-01", "--actor", "cli:test",
        "--decision-uri", "https://regulations.example/decisions/1",
    )  # fmt: skip
    assert (code, revoked["result"]["dataset_version"]) == (0, 3)
    code, twice = await cli(
        "add-adjustment", "--revokes", amended["result"]["adjustment_ids"][0],
        "--reason", "Again", "--effective-on", "2031-07-02", "--actor", "cli:test",
    )  # fmt: skip
    assert (code, twice["error"]["code"]) == (1, "VERSION_CONFLICT")
    await session.rollback()
    creators = set(await session.scalars(select(DatasetRelease.created_by)))
    assert creators == {"cli:test"}
    assert await _count(session, PointAdjustment) == 3


@pytest.mark.parametrize(
    ("override", "error"),
    [
        (("--competition", "nope"), "UNKNOWN_COMPETITION"),
        (("--season", "2099"), "UNKNOWN_SEASON"),
        (("--stage", "nope"), "UNKNOWN_STAGE"),
        (("--club", "nope"), "UNKNOWN_PARTICIPATION"),
        (("--round", "9"), "UNKNOWN_ROUND"),
        (("--points", "0"), "INVALID_ADJUSTMENT"),
    ],
)
async def test_add_adjustment_rejections(
    cli: Any, session: AsyncSession, override: tuple[str, str], error: str
) -> None:
    await _structure(session)
    argv = [*ADJUST, "--points", "-3", "--reason", "Fictional"]
    flag, value = override
    if flag in argv:
        argv[argv.index(flag) + 1] = value
    else:
        argv += [flag, value]
    code, body = await cli(*argv)
    assert (code, body["error"]["code"]) == (1, error)
    assert await _count(session, DatasetRelease) == 0


async def test_map_club(cli: Any, session: AsyncSession) -> None:
    await _structure(session)
    await register_source(
        session, slug="fonte-ficticia", name="Fonte fictícia", kind=SourceKind.DATASET,
        homepage_url="https://fonte.example/", is_synthetic=True,
        synthetic_uses=SourceUses(storage=True, display=True),
    )  # fmt: skip
    base = ("map-club", "--source", "fonte-ficticia", "--club", "clube-um", "--actor", "cli:test")
    code, dry = await cli(*base, "--external-id", "c-1", "--confirm", "--dry-run")
    assert (code, dry["result"]["status"]) == (0, "confirmed")
    assert await _count(session, ExternalMapping) == 0
    code, proposed = await cli(*base, "--external-id", "c-1", "--note", "Same crest")
    assert (code, proposed["result"]["status"]) == (0, "proposed")
    code, later = await cli(*base, "--external-id", "c-1", "--confirm")  # confirms it (03.3b)
    assert (code, later["result"]["status"], later["result"]["created"]) == (0, "confirmed", False)
    assert later["result"]["mapping_id"] == proposed["result"]["mapping_id"]
    code, confirmed = await cli(*base, "--external-id", "c-2")
    assert (code, confirmed["result"]["status"]) == (0, "proposed")
    await session.rollback()
    reviewers = set(await session.scalars(select(ExternalMapping.reviewed_by)))
    assert reviewers == {None, "cli:test"}
    code, body = await cli(
        "map-club", "--source", "nope", "--club", "clube-um", "--external-id", "x",
        "--actor", "cli:test",
    )  # fmt: skip
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_SOURCE")
    code, body = await cli(
        "map-club", "--source", "fonte-ficticia", "--club", "nope", "--external-id", "x",
        "--actor", "cli:test",
    )  # fmt: skip
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_CLUB")


async def test_validate_rules_reports_structure_issues(cli: Any, session: AsyncSession) -> None:
    await _structure(session, broken=True)
    code, body = await cli("validate-rules", str(RULES_2031), "--season", f"{COMPETITION}/2031")
    assert code == 1
    assert body["error"]["code"] == "STRUCTURE_ISSUES"
    assert body["result"]["file"]["version"] == "2031"
    codes = {issue["code"] for issue in body["result"]["season"]["issues"]}
    assert "UNKNOWN_TARGET_STAGE" in codes
    code, body = await cli("validate-rules", "--season", f"{COMPETITION}/1999")
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_SEASON")
    code, body = await cli("validate-rules", "--season", "nope/2031")
    assert (code, body["error"]["code"]) == (1, "UNKNOWN_COMPETITION")


async def test_an_unmapped_constraint_failure_is_a_rejection(
    cli: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def violates(*args: object) -> dict[str, Any]:
        del args
        raise IntegrityError("INSERT ...", {"secret": "value-marker"}, Exception("detail"))

    monkeypatch.setitem(admin.HANDLERS, "seed-demo", violates)
    code, body = await cli("seed-demo", "--dry-run")
    assert (code, body["error"]["code"]) == (1, "CONSTRAINT_VIOLATION")
    assert "value-marker" not in json.dumps(body)
