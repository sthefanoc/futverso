"""Admin CLI without a database: usage, rules files, refusals and the audit line."""

import io
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from futverso.cli import admin
from futverso.core.config import Settings
from futverso.seed.demo import RULESET_DIR
from tests.conftest import UNREACHABLE_DB_PASSWORD, SettingsFactory

RULES_2031 = RULESET_DIR / "liga-ficticia-demo-2031.json"


def _run(argv: list[str], **kwargs: Any) -> tuple[int, dict[str, Any] | None, list[dict[str, Any]]]:
    out, err = io.StringIO(), io.StringIO()
    code = admin.main(argv, stdout=out, stderr=err, **kwargs)
    body = json.loads(out.getvalue()) if out.getvalue() else None
    audit = [json.loads(line) for line in err.getvalue().splitlines() if line.startswith("{")]
    return code, body, audit


def _no_engine(settings: Settings) -> AsyncEngine:
    del settings
    raise AssertionError("no database connection expected")


def test_help_exits_zero() -> None:
    code, body, audit = _run(["--help"])
    assert (code, body, audit) == (0, None, [])


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["unknown"],
        ["validate-rules"],
        ["import-rules", "x.json"],  # --actor is required
        ["import-rules", "x.json", "--actor", "Not A Handle"],
        ["seed-demo", "--actor", "UPPER"],
        ["validate-rules", "--season", "no-label"],
        ["map-club", "--source", "Bad Slug", "--external-id", "1", "--club", "c", "--actor", "a"],
        ["add-adjustment", "--reason", "r", "--effective-on", "2031-01-01", "--actor", "a"],
        ["add-adjustment", "--reason", "r", "--effective-on", "31/01/2031", "--actor", "a"],
        ["add-adjustment", "--amends", "nope", "--reason", "r", "--effective-on", "2031-01-01",
         "--actor", "a"],
        ["add-adjustment", "--amends", "00000000-0000-0000-0000-000000000001", "--reason", "r",
         "--effective-on", "2031-01-01", "--actor", "a"],
        ["add-adjustment", "--revokes", "00000000-0000-0000-0000-000000000001", "--points", "1",
         "--reason", "r", "--effective-on", "2031-01-01", "--actor", "a"],
        ["add-adjustment", "--revokes", "00000000-0000-0000-0000-000000000001", "--club", "c",
         "--reason", "r", "--effective-on", "2031-01-01", "--actor", "a"],
        ["add-adjustment", "--competition", "c", "--season", "2031", "--stage", "s", "--club",
         "c", "--points", "x", "--reason", "r", "--effective-on", "2031-01-01", "--actor", "a"],
    ],
)  # fmt: skip
def test_bad_usage_exits_two(argv: list[str]) -> None:
    code, body, audit = _run(argv, engine_factory=_no_engine)
    assert code == 2
    assert body is None
    assert audit[0]["exit_code"] == 2
    assert audit[0]["outcome"] == "failed"


def test_validate_a_rules_file_offline() -> None:
    code, body, audit = _run(["validate-rules", str(RULES_2031)], engine_factory=_no_engine)
    assert code == 0
    assert body is not None
    assert body["ok"] is True
    assert body["result"]["file"]["version"] == "2031"
    assert len(body["result"]["file"]["checksum"]) == 64
    assert audit[0]["command"] == "validate-rules"
    assert audit[0]["exit_code"] == 0
    assert "duration_ms" in audit[0]


def _write(tmp_path: Path, document: object) -> Path:
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_an_invalid_configuration_lists_errors_without_values(tmp_path: Path) -> None:
    document = json.loads(RULES_2031.read_text(encoding="utf-8"))
    document["config"]["scoring"] = {"win": 1, "draw": 3, "loss": 0}
    document["config"]["tie_breakers"] = ["secret-marker"]
    code, body, _ = _run(["validate-rules", str(_write(tmp_path, document))])
    assert code == 1
    assert body is not None
    assert body["error"]["code"] == "INVALID_RULESET"
    assert body["error"]["errors"]
    assert "secret-marker" not in json.dumps(body)


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (None, "INVALID_RULES_FILE"),  # missing file
        (b"\xff\xfe", "INVALID_RULES_FILE"),
        (b"{not json", "INVALID_RULES_FILE"),
        (b'{"competition": "x"}', "INVALID_RULES_FILE"),
        (b" " * (1_000_001), "INVALID_RULES_FILE"),
    ],
)
def test_unreadable_or_malformed_files(tmp_path: Path, content: bytes | None, code: str) -> None:
    path = tmp_path / "rules.json"
    if content is not None:
        path.write_bytes(content)
    exit_code, body, _ = _run(["validate-rules", str(path)])
    assert exit_code == 1
    assert body is not None
    assert body["error"]["code"] == code


def test_envelope_errors_name_the_fields(tmp_path: Path) -> None:
    document = json.loads(RULES_2031.read_text(encoding="utf-8"))
    document["regulation_uri"] = "http://insecure.example/x"
    document["extra"] = True
    _, body, _ = _run(["validate-rules", str(_write(tmp_path, document))])
    assert body is not None
    locations = {tuple(item["loc"]) for item in body["error"]["errors"]}
    assert locations == {("regulation_uri",), ("extra",)}


def test_seed_is_refused_outside_local_and_test(make_settings: SettingsFactory) -> None:
    code, body, audit = _run(
        ["seed-demo"],
        settings_factory=lambda: make_settings(APP_ENV="staging"),
        engine_factory=_no_engine,
    )
    assert code == 3
    assert body is not None
    assert body["error"]["code"] == "SEED_REFUSED"
    assert audit[0]["actor"] == "seed:demo"
    assert audit[0]["exit_code"] == 3


def test_an_unreachable_database_exits_three_without_the_url(
    make_settings: SettingsFactory,
) -> None:
    code, body, audit = _run(
        ["import-rules", str(RULES_2031), "--actor", "cli:test"],
        settings_factory=make_settings,
    )
    assert code == 3
    assert body is not None
    assert body["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert UNREACHABLE_DB_PASSWORD not in json.dumps(body)
    assert audit[0]["actor"] == "cli:test"
    assert audit[0]["dry_run"] is False


def test_an_unreachable_database_fails_validate_season(make_settings: SettingsFactory) -> None:
    code, body, _ = _run(
        ["validate-rules", "--season", "liga/2031"], settings_factory=make_settings
    )
    assert code == 3
    assert body is not None
    assert body["error"]["code"] == "DATABASE_UNAVAILABLE"
