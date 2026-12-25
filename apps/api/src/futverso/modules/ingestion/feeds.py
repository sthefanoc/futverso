"""Which feed files ingestion may read: only ``.csv`` files inside one directory.

The directory is ``INGEST_FILES_DIR`` or, unset, the packaged fictional feeds. Shared by
the admin CLI's ``ingest sync`` and the scheduled sync task (ADR-027).
"""

from pathlib import Path
from typing import ClassVar

from futverso.core.config import Settings
from futverso.core.errors import AppError

DEFAULT_FEED_DIR = Path(__file__).resolve().parents[2] / "seed" / "ingestion"


class FeedNotAllowedError(AppError):
    """The feed is refused. Neither the path nor which check failed is ever reported."""

    status: ClassVar[int] = 422
    code: ClassVar[str] = "FILE_NOT_ALLOWED"

    def __init__(self) -> None:
        super().__init__("The file is not an allowed ingestion feed.")


def feed_root(settings: Settings) -> Path:
    return settings.INGEST_FILES_DIR or DEFAULT_FEED_DIR


def resolve_feed(raw: str, root: Path) -> Path:
    """The feed file ``raw`` names, if it is a ``.csv`` file inside ``root``.

    Relative paths are relative to ``root``, never to the working directory. Symlinks and
    ``..`` are resolved first, so neither can leave ``root``. Any failure is the same
    fixed error: which check failed, and the path, are never reported.
    """
    resolved: Path | None = None
    try:
        base = root.resolve(strict=True)
        candidate = Path(raw)
        found = (candidate if candidate.is_absolute() else base / candidate).resolve(strict=True)
        if found.is_relative_to(base) and found.is_file() and found.suffix == ".csv":
            resolved = found
    except (OSError, RuntimeError, ValueError):
        resolved = None
    if resolved is None:
        raise FeedNotAllowedError
    return resolved
