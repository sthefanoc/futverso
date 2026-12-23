"""Keyset pagination contract shared by list endpoints (ADR-016).

Every list response is ``{items, next_cursor, meta}``. Sorts are fixed per endpoint and
always end with ``id``, so the order is total and stable. A cursor is an opaque,
unsigned token: base64url (no padding) of compact JSON
``{"v": 1, "s": <scope>, "f": <filters fingerprint>, "k": [<sort keys>]}``.

The cursor is bound to its endpoint (``s``) and to the filters it was issued for
(``f``); replaying it elsewhere or with other filters is rejected. It is not signed: it
holds no secret, its keys only ever become bound SQL parameters, and tampering can only
move the page position. Raw tokens are never logged (the access log omits query
strings).
"""

import base64
import binascii
import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Annotated, ClassVar

from pydantic import BaseModel, Field

from futverso.core.errors import AppError

CURSOR_VERSION = 1
MAX_CURSOR_LENGTH = 512
DEFAULT_LIMIT = 25
MAX_LIMIT = 100

Limit = Annotated[int, Field(ge=1, le=MAX_LIMIT, description=f"Page size (1 to {MAX_LIMIT}).")]
Cursor = Annotated[
    str | None,
    Field(description="Opaque cursor from a previous page's `next_cursor`."),
]


class InvalidCursorError(AppError):
    status: ClassVar[int] = 400
    code: ClassVar[str] = "INVALID_CURSOR"

    def __init__(self) -> None:
        super().__init__("The cursor is invalid for this request.")


class ListMeta(BaseModel):
    limit: int = Field(description="Page size used for this response.")


def _fingerprint(filters: Mapping[str, object]) -> str:
    canonical = json.dumps(filters, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def encode_cursor(scope: str, filters: Mapping[str, object], keys: Sequence[str]) -> str:
    """Encode the sort keys of the last returned row into a cursor."""
    payload = {"v": CURSOR_VERSION, "s": scope, "f": _fingerprint(filters), "k": list(keys)}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_cursor(token: str, scope: str, filters: Mapping[str, object], arity: int) -> list[str]:
    """Return the ``arity`` string sort keys of ``token``.

    Raises:
        InvalidCursorError: the token is too long, malformed, from another endpoint or
            version, issued for other filters, or carries keys of the wrong shape.
    """
    if not token or len(token) > MAX_CURSOR_LENGTH:
        raise InvalidCursorError
    try:
        raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        payload: object = json.loads(raw)
    except (binascii.Error, ValueError):
        raise InvalidCursorError from None
    if not isinstance(payload, dict):
        raise InvalidCursorError
    data: dict[str, object] = payload  # pyright: ignore[reportUnknownVariableType]
    keys = data.get("k")
    if (
        set(data) != {"v", "s", "f", "k"}
        or data.get("v") != CURSOR_VERSION
        or data.get("s") != scope
        or data.get("f") != _fingerprint(filters)
        or not isinstance(keys, list)
    ):
        raise InvalidCursorError
    values: list[object] = keys  # pyright: ignore[reportUnknownVariableType]
    if len(values) != arity or not all(isinstance(key, str) and key for key in values):
        raise InvalidCursorError
    return [str(key) for key in values]


# Typed cursor keys. Keys travel as strings, so each type has one canonical spelling and
# a strict parser: ASCII digits only (never ``\d``, which matches other scripts), no
# spaces, signs or offsets other than ``Z``. Anything else is ``INVALID_CURSOR``.
_DATE_KEY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIMESTAMP_KEY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def date_key(value: date) -> str:
    """The canonical cursor spelling of a date: ``YYYY-MM-DD``."""
    return value.isoformat()


def parse_date_key(value: str) -> date:
    if _DATE_KEY.fullmatch(value) is None:
        raise InvalidCursorError
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise InvalidCursorError from None


def timestamp_key(value: datetime) -> str:
    """The canonical cursor spelling of an aware timestamp: UTC, microseconds, ``Z``."""
    if value.tzinfo is None:
        msg = "cursor timestamps must be timezone-aware"
        raise ValueError(msg)
    return value.astimezone(UTC).strftime(_TIMESTAMP_FORMAT)


def parse_timestamp_key(value: str) -> datetime:
    if _TIMESTAMP_KEY.fullmatch(value) is None:
        raise InvalidCursorError
    try:
        return datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        raise InvalidCursorError from None


def parse_uuid_key(value: str) -> uuid.UUID:
    """A UUID key in its canonical lowercase hyphenated form only."""
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise InvalidCursorError from None
    if str(parsed) != value:
        raise InvalidCursorError
    return parsed
