"""A fictional JSON match feed over the packaged demo CSVs, for the HTTP harness (ADR-028).

Run it with ``uvicorn --factory futverso.seed.fictional_feed:create_app``. Refused outside
the ``local`` and ``test`` environments. When ``FICTIONAL_FEED_API_KEY`` is set, every
``/v1`` route needs it in the ``INGEST_HTTP_API_KEY_HEADER`` header (``X-Api-Key``).

- ``GET /healthz``: ``{"status": "ok"}``, no key needed;
- ``GET /v1/competitions``: ``{"items": [{"id", "name"}]}``;
- ``GET /v1/competitions/{ref}/seasons``: ``{"items": [{"id", "label"}]}``;
- ``GET /v1/seasons/{ref}/matches?page_size=N&cursor=v1:<offset>``:
  ``{"items": [row], "next_cursor": "v1:<offset>" | null}``, each row keyed by the CSV
  header with string or null values.
"""

import csv
import hmac
import os
import re
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query

from futverso.modules.ingestion.feeds import DEFAULT_FEED_DIR
from futverso.modules.ingestion.synthetic_csv import HEADER, MAX_PAGE_SIZE

_ALLOWED_ENVS = frozenset({"local", "test"})
_CURSOR = re.compile(r"v1:(0|[1-9][0-9]{0,6})")
_PAGE_SIZE = re.compile(r"[1-9][0-9]{0,2}")

Row = dict[str, str | None]


def load_rows(feed_dir: Path = DEFAULT_FEED_DIR) -> list[Row]:
    """Every row of every ``.csv`` in ``feed_dir``, in file-name then file order."""
    rows: list[Row] = []
    for path in sorted(feed_dir.glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            if tuple(next(reader, ())) != HEADER:
                raise ValueError("a feed file does not have the expected header")
            rows += [{k: cell or None for k, cell in zip(HEADER, cells, strict=True)}
                     for cells in reader]  # fmt: skip
    return rows


def create_app(
    *,
    app_env: str | None = None,
    api_key: str | None = None,
    api_key_header: str | None = None,
    feed_dir: Path = DEFAULT_FEED_DIR,
) -> FastAPI:
    """The feed app; unset arguments are read from the environment."""
    env = app_env if app_env is not None else os.environ.get("APP_ENV", "local")
    if env not in _ALLOWED_ENVS:
        raise RuntimeError("The fictional feed runs only in the local and test environments.")
    key = api_key if api_key is not None else os.environ.get("FICTIONAL_FEED_API_KEY") or None
    header = api_key_header or os.environ.get("INGEST_HTTP_API_KEY_HEADER") or "X-Api-Key"
    rows = load_rows(feed_dir)

    def authorize(
        supplied: Annotated[str | None, Header(alias=header, include_in_schema=False)] = None,
    ) -> None:
        if key is not None and not hmac.compare_digest((supplied or "").encode(), key.encode()):
            raise HTTPException(status_code=401, detail="unauthorized")

    app = FastAPI(title="Futverso fictional feed", docs_url=None, redoc_url=None, openapi_url=None)
    v1 = APIRouter(prefix="/v1", dependencies=[Depends(authorize)])

    @app.get("/healthz")
    def healthz() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"status": "ok"}

    @v1.get("/competitions")
    def competitions() -> dict[str, object]:  # pyright: ignore[reportUnusedFunction]
        refs = sorted({row["competition_ref"] for row in rows if row["competition_ref"]})
        return {"items": [{"id": ref, "name": ref} for ref in refs]}

    @v1.get("/competitions/{competition_ref}/seasons")
    def seasons(competition_ref: str) -> dict[str, object]:  # pyright: ignore[reportUnusedFunction]
        refs = sorted(
            {
                r["season_ref"]
                for r in rows
                if r["competition_ref"] == competition_ref and r["season_ref"]
            }
        )
        if not refs:
            raise HTTPException(status_code=404, detail="not found")
        return {"items": [{"id": ref, "label": ref} for ref in refs]}

    @v1.get("/seasons/{season_ref}/matches")
    def matches(  # pyright: ignore[reportUnusedFunction]
        season_ref: str,
        page_size: Annotated[str, Query()] = "200",
        cursor: Annotated[str | None, Query()] = None,
    ) -> dict[str, object]:
        season = [row for row in rows if row["season_ref"] == season_ref]
        if not season:
            raise HTTPException(status_code=404, detail="not found")
        parsed = _CURSOR.fullmatch(cursor) if cursor is not None else None
        offset = int(parsed[1]) if parsed else 0
        if (
            _PAGE_SIZE.fullmatch(page_size) is None
            or int(page_size) > MAX_PAGE_SIZE
            or (cursor is not None and (parsed is None or offset > len(season)))
        ):
            raise HTTPException(status_code=400, detail="bad request")
        end = min(offset + int(page_size), len(season))
        return {
            "items": season[offset:end],
            "next_cursor": f"v1:{end}" if end < len(season) else None,
        }

    app.include_router(v1)
    return app
