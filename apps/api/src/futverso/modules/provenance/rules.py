"""Pure provenance helpers: the canonical payload form and its checksum."""

import hashlib
import json
import re
from typing import Any

from futverso.modules.provenance.errors import ProvenanceValidationError
from futverso.modules.provenance.models import MAX_PAYLOAD_BYTES

_CHECKSUM = re.compile(r"[0-9a-f]{64}")
_FICTIONAL_URL = re.compile(r"https://([a-z0-9-]+\.)*example(/.*)?")


def canonical_payload(payload: dict[str, Any]) -> bytes:
    """Sorted keys, compact separators, UTF-8. Rejects NaN and non-JSON values."""
    try:
        return json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise ProvenanceValidationError("The payload is not valid JSON.") from None


def payload_checksum(payload: dict[str, Any]) -> str:
    """SHA-256 of the canonical form. Raises if the payload exceeds the size cap."""
    canonical = canonical_payload(payload)
    if len(canonical) > MAX_PAYLOAD_BYTES:
        raise ProvenanceValidationError("The payload is too large.")
    return hashlib.sha256(canonical).hexdigest()


def is_checksum(value: str) -> bool:
    return _CHECKSUM.fullmatch(value) is not None


def is_fictional_url(value: str | None) -> bool:
    return value is None or _FICTIONAL_URL.fullmatch(value) is not None
