import base64
import json

import pytest

from futverso.core.pagination import (
    MAX_CURSOR_LENGTH,
    InvalidCursorError,
    decode_cursor,
    encode_cursor,
)

FILTERS = {"country_code": "ZZ", "active": None}


def _raw(payload: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()


def test_round_trip() -> None:
    token = encode_cursor("clubs", FILTERS, ["estrela-ficticia", "0" * 32])
    assert "=" not in token
    assert len(token) <= MAX_CURSOR_LENGTH
    assert decode_cursor(token, "clubs", FILTERS, arity=2) == ["estrela-ficticia", "0" * 32]


def test_filter_order_does_not_matter() -> None:
    token = encode_cursor("clubs", {"a": 1, "b": 2}, ["x", "y"])
    assert decode_cursor(token, "clubs", {"b": 2, "a": 1}, arity=2) == ["x", "y"]


def test_valid_payload_written_by_hand_is_accepted() -> None:
    good = encode_cursor("clubs", FILTERS, ["x", "y"])
    payload = json.loads(base64.urlsafe_b64decode(good + "=="))
    assert decode_cursor(_raw(payload), "clubs", FILTERS, arity=2) == ["x", "y"]


@pytest.mark.parametrize(
    ("label", "token"),
    [
        ("empty", ""),
        ("too long", "A" * (MAX_CURSOR_LENGTH + 1)),
        ("not base64", "!!!!"),
        ("non-ascii", "é"),
        ("not json", base64.urlsafe_b64encode(b"not json").decode()),
        ("not utf-8", base64.urlsafe_b64encode(b"\xff\xfe").decode()),
        ("json list", _raw([1, 2])),
        ("missing key", _raw({"v": 1, "s": "clubs", "k": ["x", "y"]})),
        ("extra key", _raw({"v": 1, "s": "clubs", "f": "x", "k": ["x", "y"], "z": 1})),
    ],
)
def test_malformed_tokens_are_rejected(label: str, token: str) -> None:
    del label
    with pytest.raises(InvalidCursorError):
        decode_cursor(token, "clubs", FILTERS, arity=2)


def _tampered(**changes: object) -> str:
    good = encode_cursor("clubs", FILTERS, ["x", "y"])
    payload = json.loads(base64.urlsafe_b64decode(good + "=="))
    payload.update(changes)
    return _raw(payload)


@pytest.mark.parametrize(
    "token",
    [
        _tampered(v=2),
        _tampered(s="competitions"),
        _tampered(f="0" * 16),
        _tampered(k="x"),
        _tampered(k=["x"]),
        _tampered(k=["x", "y", "z"]),
        _tampered(k=["x", 1]),
        _tampered(k=["x", ""]),
        _tampered(k=[None, "y"]),
    ],
)
def test_tampered_tokens_are_rejected(token: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor(token, "clubs", FILTERS, arity=2)


def test_cursor_is_bound_to_scope_and_filters() -> None:
    token = encode_cursor("clubs", FILTERS, ["x", "y"])
    with pytest.raises(InvalidCursorError):
        decode_cursor(token, "competitions", FILTERS, arity=2)
    with pytest.raises(InvalidCursorError):
        decode_cursor(token, "clubs", {**FILTERS, "active": True}, arity=2)


def test_error_detail_is_fixed() -> None:
    with pytest.raises(InvalidCursorError) as caught:
        decode_cursor("!!!!", "clubs", FILTERS, arity=2)
    assert caught.value.status == 400
    assert caught.value.code == "INVALID_CURSOR"
    assert "!!!!" not in caught.value.detail
