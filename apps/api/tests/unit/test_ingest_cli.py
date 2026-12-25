"""Ingestion commands of the admin CLI without a database: usage, feed paths, last resort."""

import io
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from futverso.cli import admin, ingest
from futverso.core.config import Settings

MARKER = "zz-private-marker"  # in every refused path: it must never be printed
SOURCE = ["--source", "feed", "--season-ref", "2033", "--actor", "cli:ops"]


def _no_engine(settings: Settings) -> AsyncEngine:
    del settings
    raise AssertionError("no database connection expected")


def _run(argv: list[str], **kwargs: Any) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = admin.main(argv, stdout=out, stderr=err, **kwargs)
    return code, out.getvalue(), err.getvalue()


def _settings(root: Path) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL=SecretStr("postgresql+psycopg://db.invalid/futverso"),
        INGEST_FILES_DIR=root,
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["ingest"],
        ["ingest", "sync", "f.csv", "--season-ref", "2033", "--actor", "cli:ops"],
        ["ingest", "sync", "f.csv", "--source", "feed", "--season-ref", " 2033", "--actor", "a"],
        ["ingest", "sync", "f.csv", *SOURCE, "--max-pages", "0"],
        ["ingest", "sync", "f.csv", *SOURCE, "--max-pages", "x"],
        ["ingest", "sync", "f.csv", *SOURCE, "--resume-run-id", "nope"],
        ["ingest", "report", "--source", "feed", "--season-ref", "2033", "--limit", "0"],
        ["ingest", "approve", *SOURCE, "--expect-plan", "A" * 64],
        ["ingest", "approve", *SOURCE, "--run-id", "nope"],
        ["ingest", "approve", "--source", "feed", "--season-ref", "2033"],
        ["ingest", "report", "--source", "feed", "--season-ref", "2033", "--code", "lower"],
        ["ingest", "resolve-issue", "00000000-0000-0000-0000-000000000001", "--resolution",
         "open", "--note", "n", "--actor", "cli:ops"],
        ["map-round", "--source", "feed", "--external-id", "k", "--season", "liga/2033",
         "--stage", "s", "--actor", "cli:ops"],
        ["map-season", "--source", "feed", "--external-id", "k", "--season", "no-label",
         "--actor", "cli:ops"],
        ["review-mapping", "00000000-0000-0000-0000-000000000001", "--decision", "retire",
         "--actor", "cli:ops"],
    ],
)  # fmt: skip
def test_bad_usage_exits_two(argv: list[str]) -> None:
    code, out, err = _run(argv, engine_factory=_no_engine)
    assert (code, out) == (2, "")
    assert json.loads(err.splitlines()[-1])["exit_code"] == 2


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    root, outside = tmp_path / "feeds", tmp_path / f"{MARKER}-outside"
    root.mkdir()
    outside.mkdir()
    (root / "ok.csv").write_text("x", encoding="utf-8")
    (root / f"{MARKER}.txt").write_text("x", encoding="utf-8")
    (root / f"{MARKER}-dir.csv").mkdir()
    (outside / f"{MARKER}.csv").write_text("x", encoding="utf-8")
    (root / f"{MARKER}-link.csv").symlink_to(outside / f"{MARKER}.csv")
    return root, outside


def test_refused_feed_paths_are_never_printed(tmp_path: Path) -> None:
    root, outside = _tree(tmp_path)
    refused = [
        str(outside / f"{MARKER}.csv"),  # absolute, outside the root
        f"../{MARKER}-outside/{MARKER}.csv",  # .. escape
        f"{MARKER}-link.csv",  # a symlink out of the root
        f"{MARKER}-missing.csv",
        f"{MARKER}.txt",  # not a .csv file
        f"{MARKER}-dir.csv",  # a directory
        f"{MARKER}\x00.csv",  # not a path at all
    ]
    for path in refused:
        code, out, err = _run(
            ["ingest", "sync", path, *SOURCE],
            settings_factory=lambda: _settings(root),
            engine_factory=_no_engine,
        )
        assert code == 1
        assert json.loads(out)["error"]["code"] == "FILE_NOT_ALLOWED"
        assert MARKER not in out + err
        assert "outside" not in out + err


def test_feed_paths_inside_the_root_resolve(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    assert ingest.resolve_feed("ok.csv", root) == (root / "ok.csv").resolve()
    assert ingest.resolve_feed(str(root / "ok.csv"), root) == (root / "ok.csv").resolve()
    assert ingest.resolve_feed("./ok.csv", root) == (root / "ok.csv").resolve()


def test_the_packaged_feed_is_the_default_root() -> None:
    settings = Settings(DATABASE_URL=SecretStr("postgresql+psycopg://db.invalid/futverso"))
    assert ingest.feed_root(settings) == ingest.DEFAULT_FEED_DIR
    feed = ingest.resolve_feed("futverso-demo-feed-2032.csv", ingest.DEFAULT_FEED_DIR)
    assert len(feed.read_text(encoding="utf-8").splitlines()) == 7  # header and 6 rows


def test_the_feed_directory_setting_is_validated(tmp_path: Path) -> None:
    base = {"DATABASE_URL": "postgresql+psycopg://db.invalid/futverso"}
    assert tmp_path == Settings(**base, INGEST_FILES_DIR=str(tmp_path)).INGEST_FILES_DIR  # pyright: ignore[reportArgumentType]
    assert Settings(**base, INGEST_FILES_DIR=" ").INGEST_FILES_DIR is None  # pyright: ignore[reportArgumentType]
    for bad in ("relative/feeds", str(tmp_path / "missing"), str(tmp_path / "f.csv")):
        (tmp_path / "f.csv").write_text("x", encoding="utf-8")
        with pytest.raises(ValidationError, match="INGEST_FILES_DIR"):
            Settings(**base, INGEST_FILES_DIR=bad)  # pyright: ignore[reportArgumentType]


def test_an_unexpected_error_is_internal_without_a_traceback() -> None:
    def explode() -> Settings:
        raise RuntimeError("secret-ish text from https://db.invalid/futverso")

    code, out, err = _run(["ingest", "reconcile", *SOURCE], settings_factory=explode)
    assert code == 3
    body = json.loads(out)
    assert body["error"] == {"code": "INTERNAL_ERROR", "detail": "An unexpected error occurred."}
    assert "Traceback" not in err
    assert "secret-ish" not in out + err
    assert "db.invalid" not in out + err
    audit = json.loads(err.splitlines()[-1])
    assert (audit["error_type"], audit["exit_code"], audit["command"]) == (
        "RuntimeError",
        3,
        "ingest reconcile",
    )


def test_invalid_settings_never_quote_the_url() -> None:
    def invalid() -> Settings:
        return Settings(DATABASE_URL=SecretStr("mysql://db.invalid/futverso"))

    code, out, err = _run(["ingest", "reconcile", *SOURCE], settings_factory=invalid)
    assert code == 3
    assert json.loads(out)["error"]["code"] == "SETTINGS_INVALID"
    assert "db.invalid" not in out + err
    assert "Traceback" not in err
    assert json.loads(err.splitlines()[-1])["error_type"] == "SETTINGS_INVALID"


def test_a_validation_error_after_the_settings_is_internal() -> None:
    def invalid(settings: Settings) -> AsyncEngine:
        Settings(DATABASE_URL=SecretStr("mysql://db.invalid/futverso"))
        raise AssertionError("unreachable")

    code, out, err = _run(
        ["ingest", "reconcile", *SOURCE],
        settings_factory=lambda: _settings(Path("/")),
        engine_factory=invalid,
    )
    assert (code, json.loads(out)["error"]["code"]) == (3, "INTERNAL_ERROR")
    assert "db.invalid" not in out + err
    assert json.loads(err.splitlines()[-1])["error_type"] == "ValidationError"


BACKFILL = ["ingest", "backfill", "--source", "feed", "--actor", "cli:ops"]
REFS = [arg for n in range(101) for arg in ("--season-ref", f"s{n}")]


@pytest.mark.parametrize(
    "argv",
    [
        [*BACKFILL, "--competition-ref", "liga"],  # neither --http nor --file
        [*BACKFILL, "--http", "--file", "f.csv", "--competition-ref", "liga"],
        [*BACKFILL, "--http"],  # neither --competition-ref nor --season-ref
        [*BACKFILL, "--http", "--competition-ref", " liga"],
        [*BACKFILL, "--http", "--season-ref", "2033", "--limit", "0"],
        [*BACKFILL, "--http", "--season-ref", "2033", "--max-pages", "-1"],
        [*BACKFILL, "--http", "--season-ref", "2033", "--season-ref", "2033"],
        [*BACKFILL, "--http", *REFS],
        ["ingest", "backfill", "--source", "feed", "--http", "--season-ref", "2033"],  # no actor
    ],
)
def test_backfill_bad_usage_exits_two(argv: list[str]) -> None:
    code, out, err = _run(argv, engine_factory=_no_engine)
    assert (code, out) == (2, "")
    assert json.loads(err.splitlines()[-1])["exit_code"] == 2


def test_backfill_parses_its_options() -> None:
    args = admin.parse_args(
        [*BACKFILL, "--file", "f.csv", "--competition-ref", "liga", "--season-ref", "2032",
         "--season-ref", "2033", "--limit", "1", "--max-pages", "2", "--resume", "--dry-run"]
    )  # fmt: skip
    assert args.command == "ingest backfill"
    assert (args.http, args.file, args.competition_ref) == (False, "f.csv", "liga")
    assert (args.season_ref, args.limit, args.max_pages) == (["2032", "2033"], 1, 2)
    assert (args.resume, args.dry_run) == (True, True)


def test_backfill_without_http_settings_stops_before_any_connection() -> None:
    code, out, err = _run(
        [*BACKFILL, "--http", "--competition-ref", "liga"],
        settings_factory=lambda: _settings(Path("/")),
        engine_factory=_no_engine,
    )
    assert code == 1
    assert json.loads(out)["error"] == {
        "code": "HTTP_NOT_CONFIGURED",
        "detail": "The HTTP provider is not configured.",
    }
    assert json.loads(err.splitlines()[-1])["error_type"] == "HTTP_NOT_CONFIGURED"


def test_backfill_refuses_a_feed_outside_the_root_before_any_connection(tmp_path: Path) -> None:
    root, outside = _tree(tmp_path)
    code, out, err = _run(
        [*BACKFILL, "--file", str(outside / f"{MARKER}.csv"), "--season-ref", "2033"],
        settings_factory=lambda: _settings(root),
        engine_factory=_no_engine,
    )
    assert (code, json.loads(out)["error"]["code"]) == (1, "FILE_NOT_ALLOWED")
    assert MARKER not in out + err


def test_the_backfill_transport_seam_defaults_to_the_network() -> None:
    assert ingest.http_transport() is None
