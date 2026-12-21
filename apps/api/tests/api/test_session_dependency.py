"""Session dependency lifecycle with a fake session (no database).

The real-PostgreSQL proof lives in ``tests/integration/test_app_database.py``.
"""

from fastapi import APIRouter, FastAPI

from futverso.api.deps import SessionDep
from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client


class FakeSession:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def rollback(self) -> None:
        self.events.append("rollback")

    async def close(self) -> None:
        self.events.append("close")


def _app(make_settings: SettingsFactory, sessions: list[FakeSession]) -> FastAPI:
    app = create_app(make_settings(), configure_logs=False)
    router = APIRouter(prefix="/_test")

    @router.get("/ok")
    async def ok(session: SessionDep) -> dict[str, bool]:  # pyright: ignore[reportUnusedFunction]
        return {"ok": True}

    @router.get("/fail")
    async def fail(session: SessionDep) -> None:  # pyright: ignore[reportUnusedFunction]
        raise RuntimeError("boom")

    app.include_router(router)

    def factory() -> FakeSession:
        session = FakeSession()
        sessions.append(session)
        return session

    app.state.fake_session_factory = factory
    return app


async def test_session_closed_without_rollback_on_success(make_settings: SettingsFactory) -> None:
    sessions: list[FakeSession] = []
    app = _app(make_settings, sessions)
    async with running_client(app) as client:
        app.state.sessionmaker = app.state.fake_session_factory
        response = await client.get("/_test/ok")
    assert response.status_code == 200
    assert [s.events for s in sessions] == [["close"]]


async def test_session_rolled_back_and_closed_on_error(make_settings: SettingsFactory) -> None:
    sessions: list[FakeSession] = []
    app = _app(make_settings, sessions)
    async with running_client(app, raise_app_exceptions=False) as client:
        app.state.sessionmaker = app.state.fake_session_factory
        response = await client.get("/_test/fail")
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert [s.events for s in sessions] == [["rollback", "close"]]
