"""Feed resolution, shared by ``ingest sync`` and the scheduled task (moved from the CLI)."""

from pathlib import Path

import pytest

from futverso.cli import ingest
from futverso.modules.ingestion import feeds
from futverso.modules.ingestion.feeds import FeedNotAllowedError, resolve_feed


def _tree(tmp_path: Path) -> Path:
    root, outside = tmp_path / "feeds", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "ok.csv").write_text("x", encoding="utf-8")
    (root / "notes.txt").write_text("x", encoding="utf-8")
    (outside / "far.csv").write_text("x", encoding="utf-8")
    (root / "link.csv").symlink_to(outside / "far.csv")
    return root


def test_a_csv_file_inside_the_root_resolves(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    assert resolve_feed("ok.csv", root) == (root / "ok.csv").resolve()
    assert resolve_feed(str(root / "ok.csv"), root) == (root / "ok.csv").resolve()


@pytest.mark.parametrize(
    "raw", ["../outside/far.csv", "link.csv", "notes.txt", "missing.csv", "", "a\x00.csv"]
)
def test_anything_else_is_one_fixed_error(tmp_path: Path, raw: str) -> None:
    root = _tree(tmp_path)
    with pytest.raises(FeedNotAllowedError) as caught:
        resolve_feed(raw, root)
    assert (caught.value.code, caught.value.status) == ("FILE_NOT_ALLOWED", 422)
    assert caught.value.detail == "The file is not an allowed ingestion feed."
    assert str(tmp_path) not in str(caught.value)
    with pytest.raises(FeedNotAllowedError):
        resolve_feed(str(root / raw), root)


def test_the_cli_reexports_the_feed_functions() -> None:
    assert (ingest.resolve_feed, ingest.feed_root) == (feeds.resolve_feed, feeds.feed_root)
    assert ingest.DEFAULT_FEED_DIR == feeds.DEFAULT_FEED_DIR
    assert (feeds.DEFAULT_FEED_DIR / "futverso-demo-feed-2033.csv").is_file()
