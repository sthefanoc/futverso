import json
from pathlib import Path

import pytest

from futverso import __version__
from futverso.cli import openapi


def test_export_is_deterministic(tmp_path: Path) -> None:
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    assert openapi.main(["export", "--output", str(first)]) == 0
    assert openapi.main(["export", "--output", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    assert first.read_text().endswith("}\n")


def test_export_ignores_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    baseline = openapi.render_schema(openapi.build_schema())
    monkeypatch.setenv("DATABASE_URL", "mysql://not-valid")
    monkeypatch.setenv("GIT_COMMIT_SHA", "abcdef1234")
    monkeypatch.setenv("APP_ENV", "production")
    assert openapi.render_schema(openapi.build_schema()) == baseline
    assert "abcdef1234" not in baseline


def test_schema_content() -> None:
    schema = openapi.build_schema()
    assert schema["info"]["version"] == __version__
    assert schema["info"]["title"] == "Futverso API"
    assert "ProblemDetails" in schema["components"]["schemas"]
    assert set(schema["paths"]) == {
        "/health/live",
        "/health/ready",
        "/api/v1/version",
        *CATALOG_ERRORS,
    }
    for probe in ("/health/live", "/health/ready"):
        assert set(schema["paths"][probe]) == {"get", "head"}


CATALOG_ERRORS = {
    "/api/v1/competitions": {"400", "422", "500"},
    "/api/v1/competitions/{slug}": {"404", "422", "500"},
    "/api/v1/competitions/{slug}/seasons": {"400", "404", "422", "500"},
    "/api/v1/seasons/{season_id}": {"404", "422", "500"},
    "/api/v1/clubs": {"400", "422", "500"},
    "/api/v1/clubs/{club_id}": {"404", "422", "500"},
    "/api/v1/seasons/{season_id}/stages": {"400", "404", "422", "500"},
    "/api/v1/stages/{stage_id}/rounds": {"400", "404", "422", "500"},
}


def test_catalog_routes_declare_problem_responses() -> None:
    paths = openapi.build_schema()["paths"]
    for path, errors in CATALOG_ERRORS.items():
        operation = paths[path]["get"]
        assert operation["tags"] == ["catalog"]
        responses = operation["responses"]
        assert set(responses) == {"200", *errors}, path
        for status in errors:
            content = responses[status]["content"]
            assert set(content) == {"application/problem+json"}, (path, status)
            assert content["application/problem+json"]["schema"] == {
                "$ref": "#/components/schemas/ProblemDetails"
            }


def test_catalog_schemas_hide_internal_fields() -> None:
    schemas = openapi.build_schema()["components"]["schemas"]
    internal = {
        "normalized_name", "created_at", "updated_at", "competition_id", "participation_id",
        "group_code", "memberships",
    }  # fmt: skip
    # ``Season`` exposes ``competition_id`` on purpose (02.1b); stages and rounds do not.
    allowed = {"Season": {"competition_id"}}
    for name in (
        "Competition", "Season", "SeasonDetail", "Club", "ClubDetail", "ClubAlias", "Stage",
        "Round",
    ):  # fmt: skip
        properties = set(schemas[name]["properties"])
        assert not properties & (internal - allowed.get(name, set())), name


def test_committed_file_is_up_to_date(capsys: pytest.CaptureFixture[str]) -> None:
    assert openapi.DEFAULT_OUTPUT.name == "openapi.json"
    assert openapi.main(["export", "--check"]) == 0
    assert "up to date" in capsys.readouterr().out


def test_check_detects_drift(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "openapi.json"
    assert openapi.main(["export", "--check", "--output", str(target)]) == 1
    target.write_text(json.dumps({"stale": True}))
    assert openapi.main(["export", "--check", "--output", str(target)]) == 1
    assert "out of date" in capsys.readouterr().err


def test_default_output_in_source_checkout() -> None:
    assert openapi.default_output() == openapi.DEFAULT_OUTPUT
    assert (openapi.DEFAULT_OUTPUT.parent / "pyproject.toml").is_file()


def test_requires_output_outside_source_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = tmp_path / "site-packages" / "openapi.json"
    monkeypatch.setattr(openapi, "DEFAULT_OUTPUT", fake)
    assert openapi.default_output() is None
    assert openapi.main(["export"]) == 2
    assert "pass --output" in capsys.readouterr().err
    assert not fake.exists()
    explicit = tmp_path / "explicit.json"
    assert openapi.main(["export", "--output", str(explicit)]) == 0
    assert explicit.is_file()
