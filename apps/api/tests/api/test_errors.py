import io
import json
import logging
import re
from collections.abc import Iterator
from typing import ClassVar

import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Query

from futverso.core.errors import AppError
from futverso.core.logging import configure_logging
from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client

PROBLEM_KEYS = {"type", "title", "status", "detail", "instance", "code", "request_id"}
SECRET_MESSAGE = "db password is hunter2"  # noqa: S105 - must never reach the client


class TeapotError(AppError):
    status: ClassVar[int] = 418
    code: ClassVar[str] = "TEAPOT"
    type: ClassVar[str] = "https://futverso.test/problems/teapot"


def _app_with_test_routes(make_settings: SettingsFactory, **overrides: object) -> FastAPI:
    app = create_app(make_settings(**overrides), configure_logs=False)
    router = APIRouter(prefix="/_test")

    @router.get("/boom")
    async def boom() -> None:  # pyright: ignore[reportUnusedFunction]
        raise RuntimeError(SECRET_MESSAGE)

    @router.get("/teapot")
    async def teapot() -> None:  # pyright: ignore[reportUnusedFunction]
        raise TeapotError("Short and stout.")

    @router.get("/items")
    async def items(limit: int = Query(le=100)) -> dict[str, int]:  # pyright: ignore[reportUnusedFunction]
        return {"limit": limit}

    app.include_router(router)
    return app


def _assert_problem(response_json: dict[str, object], header_id: str) -> None:
    assert response_json.keys() >= PROBLEM_KEYS
    assert response_json["request_id"] == header_id


async def test_unknown_route_is_404_problem(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get("/api/v1/nope?token=abc")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    _assert_problem(body, response.headers["x-request-id"])
    assert body == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "Resource not found.",
        "instance": "/api/v1/nope",
        "code": "NOT_FOUND",
        "request_id": response.headers["x-request-id"],
    }


async def test_method_not_allowed_keeps_allow_header(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.post("/api/v1/version")
    assert response.status_code == 405
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["allow"] == "GET"
    body = response.json()
    _assert_problem(body, response.headers["x-request-id"])
    assert body["code"] == "METHOD_NOT_ALLOWED"
    assert body["title"] == "Method Not Allowed"


async def test_validation_error_is_422_without_input(make_settings: SettingsFactory) -> None:
    app = _app_with_test_routes(make_settings)
    async with running_client(app) as client:
        response = await client.get("/_test/items", params={"limit": "secret-input-999"})
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    _assert_problem(body, response.headers["x-request-id"])
    assert body["code"] == "VALIDATION_ERROR"
    assert body["instance"] == "/_test/items"
    assert body["errors"] == [
        {"loc": ["query", "limit"], "msg": body["errors"][0]["msg"], "type": "int_parsing"}
    ]
    assert set(body["errors"][0]) == {"loc", "msg", "type"}
    assert "secret-input-999" not in response.text


async def test_app_error_is_rendered(make_settings: SettingsFactory) -> None:
    app = _app_with_test_routes(make_settings)
    async with running_client(app) as client:
        response = await client.get("/_test/teapot")
    assert response.status_code == 418
    body = response.json()
    assert body["code"] == "TEAPOT"
    assert body["type"] == "https://futverso.test/problems/teapot"
    assert body["title"] == "I'm a Teapot"
    assert body["detail"] == "Short and stout."


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    stream = io.StringIO()
    configure_logging(logging.INFO, stream=stream)
    yield stream
    root.handlers[:] = handlers
    root.setLevel(level)


async def test_unhandled_error_is_generic_500(
    make_settings: SettingsFactory, log_stream: io.StringIO
) -> None:
    app = _app_with_test_routes(make_settings)
    async with running_client(app, raise_app_exceptions=False) as client:
        response = await client.get("/_test/boom", headers={"X-Request-ID": "boom-1"})
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["x-request-id"] == "boom-1"
    body = response.json()
    _assert_problem(body, "boom-1")
    assert body["code"] == "INTERNAL_ERROR"
    assert body["detail"] == "An unexpected error occurred."
    assert SECRET_MESSAGE not in response.text
    assert "Traceback" not in response.text
    records = [json.loads(line) for line in log_stream.getvalue().splitlines()]
    error = next(r for r in records if r["message"] == "unhandled exception")
    assert error["request_id"] == "boom-1"
    assert error["error_type"] == "RuntimeError"
    assert "Traceback" in error["exception"]
    access = next(r for r in records if r["logger"] == "futverso.access")
    assert access["status_code"] == 500
    assert access["request_id"] == "boom-1"


async def test_500_has_cors_and_request_id_and_is_logged_once(
    make_settings: SettingsFactory, log_stream: io.StringIO
) -> None:
    app = _app_with_test_routes(make_settings, ALLOWED_ORIGINS="http://web.test")
    # raise_app_exceptions=True (default): the exception must not escape the app at all.
    async with running_client(app) as client:
        response = await client.get(
            "/_test/boom", headers={"Origin": "http://web.test", "X-Request-ID": "cors-500"}
        )
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["access-control-allow-origin"] == "http://web.test"
    assert response.headers["x-request-id"] == "cors-500"
    assert response.json()["request_id"] == "cors-500"
    records = [json.loads(line) for line in log_stream.getvalue().splitlines()]
    errors = [r for r in records if r["level"] == "ERROR"]
    assert len(errors) == 1
    assert errors[0]["message"] == "unhandled exception"
    assert errors[0]["request_id"] == "cors-500"
    assert SECRET_MESSAGE in errors[0]["exception"]  # traceback stays server-side


@pytest.mark.parametrize("path", ["/health/live", "/api/v1/nope"])
async def test_valid_request_id_is_echoed(make_settings: SettingsFactory, path: str) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get(path, headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"


@pytest.mark.parametrize("inbound", ["", "has space", "x" * 129, "bad;chars"])
async def test_invalid_request_id_is_replaced(make_settings: SettingsFactory, inbound: str) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get("/api/v1/nope", headers={"X-Request-ID": inbound})
    generated = response.headers["x-request-id"]
    assert generated != inbound
    assert re.fullmatch(r"[0-9a-f]{32}", generated)
    assert response.json()["request_id"] == generated


async def test_request_id_generated_when_missing(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    async with running_client(app) as client:
        first = await client.get("/health/live")
        second = await client.get("/health/live")
    assert first.headers["x-request-id"] != second.headers["x-request-id"]


async def test_http_exception_details(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(), configure_logs=False)
    router = APIRouter(prefix="/_test")

    @router.get("/custom")
    async def custom() -> None:  # pyright: ignore[reportUnusedFunction]
        raise HTTPException(status_code=404, detail="Club not found.")

    @router.get("/structured")
    async def structured() -> None:  # pyright: ignore[reportUnusedFunction]
        raise HTTPException(status_code=409, detail={"internal": "state"})

    app.include_router(router)
    async with running_client(app) as client:
        custom_response = await client.get("/_test/custom")
        structured_response = await client.get("/_test/structured")
    assert custom_response.json()["detail"] == "Club not found."
    assert custom_response.json()["code"] == "NOT_FOUND"
    body = structured_response.json()
    assert structured_response.status_code == 409
    assert body["code"] == "HTTP_ERROR"
    assert body["detail"] == "Conflict."
    assert "internal" not in structured_response.text
