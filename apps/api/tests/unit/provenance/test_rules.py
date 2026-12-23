import hashlib

import pytest

from futverso.modules.provenance.errors import ProvenanceValidationError
from futverso.modules.provenance.models import MAX_PAYLOAD_BYTES
from futverso.modules.provenance.rules import (
    canonical_payload,
    is_checksum,
    is_fictional_url,
    payload_checksum,
)


def test_canonical_payload_sorts_keys_and_keeps_unicode() -> None:
    assert canonical_payload({"b": [1, 2], "a": "é"}) == '{"a":"é","b":[1,2]}'.encode()
    assert payload_checksum({"b": 1, "a": 2}) == payload_checksum({"a": 2, "b": 1})
    assert payload_checksum({"a": 1}) == hashlib.sha256(b'{"a":1}').hexdigest()


@pytest.mark.parametrize("payload", [{"x": float("nan")}, {"x": {1, 2}}, {"x": object()}])
def test_non_json_payloads_are_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ProvenanceValidationError):
        canonical_payload(payload)


def test_the_size_cap_applies_to_the_canonical_form() -> None:
    overhead = len(b'{"x":""}')
    payload_checksum({"x": "a" * (MAX_PAYLOAD_BYTES - overhead)})
    with pytest.raises(ProvenanceValidationError):
        payload_checksum({"x": "a" * (MAX_PAYLOAD_BYTES - overhead + 1)})


def test_checksum_format() -> None:
    assert is_checksum("0" * 64)
    assert not is_checksum("A" * 64)
    assert not is_checksum("0" * 63)


@pytest.mark.parametrize(
    ("url", "fictional"),
    [
        (None, True),
        ("https://example", True),
        ("https://dados.example/termos", True),
        ("https://a.b.example", True),
        ("http://dados.example/", False),
        ("https://dados.example.invalid/", False),
        ("https://exampleXexample/", False),
    ],
)
def test_fictional_urls(url: str | None, fictional: bool) -> None:
    assert is_fictional_url(url) is fictional
