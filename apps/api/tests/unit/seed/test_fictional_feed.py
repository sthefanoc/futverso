"""The fictional feed app over ``httpx.ASGITransport`` (in process, no socket)."""

from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from futverso.seed import fictional_feed
from futverso.seed.fictional_feed import create_app

KEY = "fictional-key"


def client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://feed.example")


async def test_routes_and_pagination() -> None:
    async with client(create_app(app_env="test", api_key="")) as http:
        assert (await http.get("/healthz")).json() == {"status": "ok"}
        assert (await http.get("/v1/competitions")).json() == {
            "items": [{"id": "liga-ficticia-demo", "name": "liga-ficticia-demo"}]
        }
        seasons = await http.get("/v1/competitions/liga-ficticia-demo/seasons")
        assert seasons.json()["items"] == [
            {"id": "2032", "label": "2032"}, {"id": "2033", "label": "2033"},
        ]  # fmt: skip
        first = (await http.get("/v1/seasons/2033/matches", params={"page_size": 4})).json()
        assert [len(first["items"]), first["next_cursor"]] == [4, "v1:4"]
        last = await http.get("/v1/seasons/2033/matches", params={"page_size": 6, "cursor": "v1:4"})
        assert [len(last.json()["items"]), last.json()["next_cursor"]] == [6, None]
        assert {row["season_ref"] for row in first["items"] + last.json()["items"]} == {"2033"}
        assert first["items"][0]["round_ref"] == "r01"
        assert first["items"][0]["leg"] is None


@pytest.mark.parametrize(
    ("path", "params", "status"),
    [
        ("/v1/competitions/zz-unknown/seasons", {}, 404),
        ("/v1/seasons/2099/matches", {}, 404),
        ("/v1/seasons/2033/matches", {"page_size": "0"}, 400),
        ("/v1/seasons/2033/matches", {"page_size": "501"}, 400),
        ("/v1/seasons/2033/matches", {"page_size": "x"}, 400),
        ("/v1/seasons/2033/matches", {"cursor": "v1:11"}, 400),
        ("/v1/seasons/2033/matches", {"cursor": "4"}, 400),
    ],
)
async def test_unknown_refs_and_bad_parameters(
    path: str, params: dict[str, str], status: int
) -> None:
    async with client(create_app(app_env="test", api_key="")) as http:
        assert (await http.get(path, params=params)).status_code == status


async def test_the_key_is_required_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("FICTIONAL_FEED_API_KEY", KEY)
    monkeypatch.setenv("INGEST_HTTP_API_KEY_HEADER", "X-Feed-Key")
    compared: list[tuple[bytes, bytes]] = []
    original = fictional_feed.hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        compared.append((a, b))
        return original(a, b)

    monkeypatch.setattr(fictional_feed.hmac, "compare_digest", spy)
    async with client(create_app()) as http:
        assert (await http.get("/healthz")).status_code == 200
        assert (await http.get("/v1/competitions")).status_code == 401
        wrong = await http.get("/v1/competitions", headers={"X-Feed-Key": "wrong-key"})
        assert wrong.status_code == 401
        assert KEY not in wrong.text
        ok = await http.get("/v1/competitions", headers={"X-Feed-Key": KEY})
        assert ok.status_code == 200
        assert (await http.get("/openapi.json")).status_code == 404
    assert compared[-1] == (KEY.encode(), KEY.encode())


@pytest.mark.parametrize("env", ["staging", "production"])
def test_refused_outside_local_and_test(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    with pytest.raises(RuntimeError, match="local and test"):
        create_app(app_env=env)
    monkeypatch.setenv("APP_ENV", env)
    with pytest.raises(RuntimeError, match="local and test"):
        create_app()


def test_a_feed_file_with_another_header_is_refused(tmp_path: Path) -> None:
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="header"):
        create_app(app_env="test", feed_dir=tmp_path)
