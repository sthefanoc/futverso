import re

import pytest

from futverso.core.request_id import (
    bind_request_id,
    get_request_id,
    request_id_from_scope,
    sanitize_request_id,
)

GENERATED = re.compile(r"^[0-9a-f]{32}$")


@pytest.mark.parametrize("value", ["abc-123", "A.b_c-9", "x" * 128])
def test_valid_request_id_kept(value: str) -> None:
    assert sanitize_request_id(value) == value


@pytest.mark.parametrize(
    "value", [None, "", "x" * 129, "has space", "line\nbreak", "semi;colon", "ünïcode"]
)
def test_invalid_request_id_replaced(value: str | None) -> None:
    result = sanitize_request_id(value)
    assert result != value
    assert GENERATED.fullmatch(result)


def test_generated_ids_are_unique() -> None:
    assert sanitize_request_id(None) != sanitize_request_id(None)


def test_bind_request_id_resets_context() -> None:
    assert get_request_id() is None
    with bind_request_id("abc"):
        assert get_request_id() == "abc"
    assert get_request_id() is None


def test_request_id_from_scope() -> None:
    assert request_id_from_scope({}) is None
    assert request_id_from_scope({"state": {}}) is None
    assert request_id_from_scope({"state": {"request_id": 1}}) is None
    assert request_id_from_scope({"state": {"request_id": "abc"}}) == "abc"
