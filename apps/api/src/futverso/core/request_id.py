"""Request ID propagation and per-request access logging (pure ASGI middleware)."""

import logging
import re
import time
import uuid
from collections.abc import Generator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_STATE_KEY = "request_id"

request_id_var: ContextVar[str | None] = ContextVar("futverso_request_id", default=None)

access_logger = logging.getLogger("futverso.access")


def generate_request_id() -> str:
    """Return a new random request ID."""
    return uuid.uuid4().hex


def sanitize_request_id(value: str | None) -> str:
    """Return ``value`` if it is a safe request ID, otherwise a freshly generated one."""
    if value is not None and _REQUEST_ID_RE.fullmatch(value):
        return value
    return generate_request_id()


def get_request_id() -> str | None:
    """Return the request ID bound to the current context, if any."""
    return request_id_var.get()


def request_id_from_scope(scope: MutableMapping[str, Any]) -> str | None:
    """Return the request ID stored in the ASGI scope state by the middleware, if any."""
    state: object = scope.get("state")
    if isinstance(state, dict):
        value: object = cast(dict[str, object], state).get(_STATE_KEY)
        if isinstance(value, str):
            return value
    return None


@contextmanager
def bind_request_id(request_id: str) -> Generator[None]:
    """Bind ``request_id`` to the current context for the duration of the block."""
    token = request_id_var.set(request_id)
    try:
        yield
    finally:
        request_id_var.reset(token)


class RequestContextMiddleware:
    """Assign a request ID, echo it in the response and emit one access log line.

    Implemented as pure ASGI middleware (rather than ``BaseHTTPMiddleware``) so that the
    context variable is visible to the endpoint, streaming bodies are not buffered and
    exceptions propagate unchanged to Starlette's error middleware.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inbound: str | None = None
        for name, value in scope.get("headers", []):
            if name.lower() == b"x-request-id":
                inbound = value.decode("latin-1")
                break
        request_id = sanitize_request_id(inbound)
        scope.setdefault("state", {})[_STATE_KEY] = request_id

        status_code = 500
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        with bind_request_id(request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            finally:
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                access_logger.info(
                    "request completed",
                    extra={
                        "method": scope.get("method"),
                        "path": scope.get("path"),
                        "status_code": status_code,
                        "duration_ms": duration_ms,
                    },
                )
