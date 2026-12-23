"""Central RFC 9457 Problem Details error handling."""

import logging
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any, ClassVar, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from futverso.core.request_id import (
    REQUEST_ID_HEADER,
    bind_request_id,
    generate_request_id,
    get_request_id,
    request_id_from_scope,
)

PROBLEM_JSON_MEDIA_TYPE = "application/problem+json"
DEFAULT_PROBLEM_TYPE = "about:blank"
INTERNAL_ERROR_DETAIL = "An unexpected error occurred."
VALIDATION_ERROR_DETAIL = "The request is invalid."

logger = logging.getLogger("futverso.errors")

_DEFAULT_HTTP_DETAILS: dict[int, tuple[str, str]] = {
    404: ("NOT_FOUND", "Resource not found."),
    405: ("METHOD_NOT_ALLOWED", "Method not allowed."),
}


def _reason_phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


class ValidationErrorItem(BaseModel):
    """One validation failure. Never includes the submitted value."""

    loc: list[str | int]
    msg: str
    type: str


class ProblemDetails(BaseModel):
    """RFC 9457 problem document returned for every error response."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "type": "about:blank",
                "title": "Not Found",
                "status": 404,
                "detail": "Resource not found.",
                "instance": "/api/v1/nope",
                "code": "NOT_FOUND",
                "request_id": "3f2c1e0b9a8d4c7e8f6a5b4c3d2e1f00",
            }
        }
    )

    type: str = Field(default=DEFAULT_PROBLEM_TYPE, description="Problem type URI.")
    title: str = Field(description="HTTP reason phrase or short summary.")
    status: int = Field(description="HTTP status code.")
    detail: str = Field(description="Human-readable explanation, never a stack trace.")
    instance: str = Field(description="Request path (query string omitted).")
    code: str = Field(description="Stable machine-readable error code.")
    request_id: str = Field(description="Same value as the X-Request-ID response header.")
    errors: list[ValidationErrorItem] | None = Field(
        default=None, description="Validation failures (422 only)."
    )


_PROBLEM_DESCRIPTIONS: dict[int, str] = {
    400: "Bad request",
    404: "Not found",
    409: "Conflict",
    422: "Validation error",
    500: "Internal server error",
}


def problem_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI ``responses`` declaring Problem Details for each status (per route)."""
    return {
        status: {
            "description": _PROBLEM_DESCRIPTIONS.get(status, _reason_phrase(status)),
            "model": ProblemDetails,
            "content": {PROBLEM_JSON_MEDIA_TYPE: {}},
        }
        for status in statuses
    }


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = problem_responses(422, 500)


def move_problem_schemas_to_problem_json(schema: dict[str, Any]) -> dict[str, Any]:
    """Declare Problem Details responses only under ``application/problem+json``.

    FastAPI always places a response ``model`` under ``application/json``. For responses
    that also declare ``application/problem+json`` this moves the schema there instead, so
    the OpenAPI document matches what the handlers actually send. Mutates and returns
    ``schema``.
    """
    paths: dict[str, Any] = schema.get("paths", {})
    for operations in paths.values():
        for operation in cast(dict[str, Any], operations).values():
            responses: dict[str, Any] = cast(dict[str, Any], operation).get("responses", {})
            for response in responses.values():
                content: dict[str, Any] = cast(dict[str, Any], response).get("content", {})
                if PROBLEM_JSON_MEDIA_TYPE in content and "application/json" in content:
                    content[PROBLEM_JSON_MEDIA_TYPE] = content.pop("application/json")
    return schema


def install_problem_openapi(app: FastAPI) -> None:
    """Wrap ``app.openapi`` so the generated document uses the problem media type."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = move_problem_schemas_to_problem_json(generate())
        return app.openapi_schema

    app.openapi = openapi


class AppError(Exception):
    """Base class for expected application errors rendered as Problem Details."""

    status: ClassVar[int] = 400
    code: ClassVar[str] = "APP_ERROR"
    title: ClassVar[str | None] = None
    type: ClassVar[str] = DEFAULT_PROBLEM_TYPE

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFoundError(AppError):
    """A requested resource does not exist (404). The detail never echoes the identifier."""

    status: ClassVar[int] = 404
    code: ClassVar[str] = "NOT_FOUND"


def _resolve_request_id(request: Request) -> str:
    return request_id_from_scope(request.scope) or get_request_id() or generate_request_id()


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str,
    title: str | None = None,
    problem_type: str = DEFAULT_PROBLEM_TYPE,
    errors: Sequence[ValidationErrorItem] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build a Problem Details response that always carries ``X-Request-ID``."""
    request_id = _resolve_request_id(request)
    problem = ProblemDetails(
        type=problem_type,
        title=title or _reason_phrase(status),
        status=status,
        detail=detail,
        instance=request.url.path,
        code=code,
        request_id=request_id,
        errors=list(errors) if errors is not None else None,
    )
    response_headers = dict(headers or {})
    response_headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(
        problem.model_dump(exclude_none=True),
        status_code=status,
        headers=response_headers,
        media_type=PROBLEM_JSON_MEDIA_TYPE,
    )


def _validation_items(raw_errors: Sequence[Any]) -> list[ValidationErrorItem]:
    items: list[ValidationErrorItem] = []
    for raw in raw_errors:
        error: Mapping[str, Any] = raw  # pydantic error dicts
        loc_raw: Sequence[Any] = error.get("loc") or ()
        items.append(
            ValidationErrorItem(
                loc=[part if isinstance(part, int) else str(part) for part in loc_raw],
                msg=str(error.get("msg", "Invalid value")),
                type=str(error.get("type", "value_error")),
            )
        )
    return items


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render Starlette/FastAPI ``HTTPException`` (404, 405, ...) as Problem Details."""
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - registered for this type
    phrase = _reason_phrase(exc.status_code)
    code, default_detail = _DEFAULT_HTTP_DETAILS.get(exc.status_code, ("HTTP_ERROR", f"{phrase}."))
    # Only a non-empty, custom string is exposed; structured details are never rendered.
    raw_detail = cast(object, exc.detail)  # FastAPI allows any JSON-able detail
    detail = (
        raw_detail
        if isinstance(raw_detail, str) and raw_detail and raw_detail != phrase
        else default_detail
    )
    return problem_response(
        request,
        status=exc.status_code,
        code=code,
        detail=detail,
        headers=exc.headers,
    )


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render request validation failures as 422 Problem Details without echoing input."""
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - registered for this type
    return problem_response(
        request,
        status=422,
        code="VALIDATION_ERROR",
        detail=VALIDATION_ERROR_DETAIL,
        errors=_validation_items(exc.errors()),
    )


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render ``AppError`` subclasses as Problem Details."""
    assert isinstance(exc, AppError)  # noqa: S101 - registered for this type
    return problem_response(
        request,
        status=exc.status,
        code=exc.code,
        detail=exc.detail,
        title=exc.title,
        problem_type=exc.type,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render unexpected errors as a generic 500; the traceback is only logged."""
    request_id = _resolve_request_id(request)
    with bind_request_id(request_id):
        logger.error(
            "unhandled exception",
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={
                "method": request.method,
                "path": request.url.path,
                "error_type": type(exc).__name__,
            },
        )
        return problem_response(
            request,
            status=500,
            code="INTERNAL_ERROR",
            detail=INTERNAL_ERROR_DETAIL,
        )


class UnhandledExceptionMiddleware:
    """Turn unexpected exceptions into a 500 problem response inside the middleware stack.

    Starlette runs ``Exception`` handlers in ``ServerErrorMiddleware``, which sits outside
    every user middleware: such responses would miss CORS headers, and the exception would
    be re-raised and logged a second time by the server. Registered as the innermost user
    middleware, this class renders the 500 itself so that CORS and request-ID middleware
    still process the response, logs the exception exactly once and does not re-raise.
    If the response has already started, the exception is re-raised unchanged.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_tracking_start(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_tracking_start)
        except Exception as exc:
            if response_started:
                raise
            response = await unhandled_exception_handler(Request(scope), exc)
            await response(scope, receive, send)


def install_exception_handlers(app: FastAPI) -> None:
    """Register all Problem Details handlers on ``app``.

    The ``Exception`` handler remains registered as a last resort for errors raised by
    outer middleware; endpoint errors are handled by ``UnhandledExceptionMiddleware``.
    """
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
