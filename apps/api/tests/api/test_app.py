import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
async def test_docs_disabled(make_settings: SettingsFactory, path: str) -> None:
    app = create_app(make_settings(APP_ENV="production"), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get(path)
        openapi = await client.get("/openapi.json")
    assert response.status_code == 404
    assert openapi.status_code == 200


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
async def test_docs_enabled(make_settings: SettingsFactory, path: str) -> None:
    app = create_app(make_settings(APP_ENV="staging", API_DOCS_ENABLED=True), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get(path)
    assert response.status_code == 200


async def test_openapi_declares_problem_details(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        schema = (await client.get("/openapi.json")).json()
    assert "ProblemDetails" in schema["components"]["schemas"]
    responses = schema["paths"]["/api/v1/version"]["get"]["responses"]
    for status in ("422", "500"):
        assert list(responses[status]["content"]) == ["application/problem+json"]


async def test_cors_disabled_without_origins(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get("/health/live", headers={"Origin": "http://web.test"})
    assert "access-control-allow-origin" not in response.headers


async def test_cors_preflight(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(ALLOWED_ORIGINS="http://web.test"), configure_logs=False)
    preflight_headers = {"Access-Control-Request-Method": "GET"}
    async with running_client(app) as client:
        allowed = await client.options(
            "/api/v1/version", headers={"Origin": "http://web.test", **preflight_headers}
        )
        denied = await client.options(
            "/api/v1/version", headers={"Origin": "http://evil.test", **preflight_headers}
        )
        simple = await client.get("/api/v1/version", headers={"Origin": "http://web.test"})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://web.test"
    assert "access-control-allow-credentials" not in allowed.headers
    assert "x-request-id" in allowed.headers
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers
    assert simple.headers["access-control-allow-origin"] == "http://web.test"
    assert "x-request-id" in simple.headers["access-control-expose-headers"].lower()


async def test_lifespan_disposes_engine(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    disposed: list[AsyncEngine] = []
    original = AsyncEngine.dispose

    async def spy(self: AsyncEngine, close: bool = True) -> None:
        disposed.append(self)
        await original(self, close)

    monkeypatch.setattr(AsyncEngine, "dispose", spy)
    app = create_app(make_settings(), configure_logs=False)
    async with app.router.lifespan_context(app):
        engine = app.state.engine
        assert disposed == []
    assert disposed == [engine]


def test_create_app_uses_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/x")
    monkeypatch.setenv("APP_ENV", "production")
    app = create_app(configure_logs=False)
    assert app.docs_url is None
    assert app.state.settings.APP_ENV == "production"
