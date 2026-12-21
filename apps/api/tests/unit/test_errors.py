from typing import Any

from fastapi import FastAPI
from starlette.requests import Request

from futverso.core.errors import (
    ProblemDetails,
    ValidationErrorItem,
    move_problem_schemas_to_problem_json,
    problem_response,
)


def _request(
    path: str = "/x", query: bytes = b"a=1", state: dict[str, Any] | None = None
) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": query,
        "headers": [],
        "app": FastAPI(),
    }
    if state is not None:
        scope["state"] = state
    return Request(scope)


def test_problem_response_shape() -> None:
    response = problem_response(
        _request("/api/v1/thing", state={"request_id": "rid-1"}),
        status=404,
        code="NOT_FOUND",
        detail="Resource not found.",
    )
    assert response.status_code == 404
    assert response.media_type == "application/problem+json"
    assert response.headers["x-request-id"] == "rid-1"
    body = ProblemDetails.model_validate_json(bytes(response.body))
    assert body.model_dump(exclude_none=True) == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "Resource not found.",
        "instance": "/api/v1/thing",
        "code": "NOT_FOUND",
        "request_id": "rid-1",
    }


def test_problem_response_generates_request_id_and_keeps_headers() -> None:
    response = problem_response(
        _request(),
        status=422,
        code="VALIDATION_ERROR",
        detail="bad",
        title="Custom",
        problem_type="https://example.test/problems/x",
        errors=[ValidationErrorItem(loc=["query", "x"], msg="m", type="t")],
        headers={"Allow": "GET"},
    )
    body = ProblemDetails.model_validate_json(bytes(response.body))
    assert body.request_id == response.headers["x-request-id"]
    assert len(body.request_id) == 32
    assert body.title == "Custom"
    assert body.type == "https://example.test/problems/x"
    assert body.instance == "/x"
    assert body.errors is not None
    assert body.errors[0].loc == ["query", "x"]
    assert response.headers["allow"] == "GET"


def test_unknown_status_title() -> None:
    response = problem_response(_request(), status=599, code="X", detail="d")
    assert ProblemDetails.model_validate_json(bytes(response.body)).title == "Error"


def test_move_problem_schemas() -> None:
    ref = {"schema": {"$ref": "#/components/schemas/ProblemDetails"}}
    schema: dict[str, Any] = {
        "paths": {
            "/a": {
                "get": {
                    "responses": {
                        "200": {"content": {"application/json": {"schema": {}}}},
                        "422": {
                            "content": {"application/problem+json": {}, "application/json": ref}
                        },
                    }
                }
            }
        }
    }
    result = move_problem_schemas_to_problem_json(schema)
    responses = result["paths"]["/a"]["get"]["responses"]
    assert responses["422"]["content"] == {"application/problem+json": ref}
    assert responses["200"]["content"] == {"application/json": {"schema": {}}}


def test_connect_timeout_floor() -> None:
    from pydantic import SecretStr

    from futverso.core.config import Settings
    from futverso.core.db import connect_timeout_seconds

    def timeout(value: float) -> int:
        settings = Settings(
            DATABASE_URL=SecretStr("postgresql://u:p@h/d"), READINESS_TIMEOUT_SECONDS=value
        )
        return connect_timeout_seconds(settings)

    assert timeout(0.5) == 2
    assert timeout(2.0) == 2
    assert timeout(2.1) == 3
    assert timeout(10) == 10
