"""Strict typed cursor keys (dates, timestamps, UUIDs) used by ``GET /matches``."""

import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from futverso.core.pagination import (
    InvalidCursorError,
    date_key,
    parse_date_key,
    parse_timestamp_key,
    parse_uuid_key,
    timestamp_key,
)

SENTINEL_DATE = "9999-12-31"
SENTINEL_TIMESTAMP = "9999-12-31T23:59:59.999999Z"


def test_date_round_trip_and_sentinel() -> None:
    assert date_key(date(2031, 8, 8)) == "2031-08-08"
    assert parse_date_key("2031-08-08") == date(2031, 8, 8)
    assert parse_date_key(SENTINEL_DATE) == date(9999, 12, 31)


def test_timestamp_round_trip_is_utc_with_microseconds() -> None:
    local = datetime(2031, 8, 8, 20, 30, tzinfo=timezone(timedelta(hours=-3)))
    key = timestamp_key(local)
    assert key == "2031-08-08T23:30:00.000000Z"
    assert parse_timestamp_key(key) == local
    assert parse_timestamp_key(key).tzinfo is UTC
    assert parse_timestamp_key(SENTINEL_TIMESTAMP) == datetime(
        9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC
    )


def test_naive_timestamp_cannot_be_encoded() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        timestamp_key(datetime(2031, 8, 8, 23, 30))


@pytest.mark.parametrize(
    "value",
    [
        "",
        " 2031-08-08",
        "2031-08-08 ",
        "+2031-08-08",
        "2031-8-8",
        "20310808",
        "2031-02-30",
        "2031-13-01",
        "\u0662\u0660\u0663\u0661-\u0660\u0668-\u0660\u0668",  # Arabic-Indic digits
        "\uff12\uff10\uff13\uff11-\uff10\uff18-\uff10\uff18",  # full-width digits
        "2031-08-08T00:00:00",
    ],
)
def test_malformed_date_keys_are_rejected(value: str) -> None:
    with pytest.raises(InvalidCursorError):
        parse_date_key(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "2031-08-08T23:30:00Z",  # missing microseconds
        "2031-08-08T23:30:00.000Z",  # milliseconds only
        "2031-08-08T23:30:00.000000+00:00",  # offset other than Z
        "2031-08-08T23:30:00.000000",  # no zone
        "2031-08-08 23:30:00.000000Z",
        " 2031-08-08T23:30:00.000000Z",
        "2031-08-08T23:30:00.000000Z ",
        "2031-02-30T23:30:00.000000Z",
        "2031-08-08T24:00:00.000000Z",
        "2031-08-08T23:30:00.000000z",
        "\uff12\uff10\uff13\uff11-08-08T23:30:00.000000Z",
    ],
)
def test_malformed_timestamp_keys_are_rejected(value: str) -> None:
    with pytest.raises(InvalidCursorError):
        parse_timestamp_key(value)


def test_uuid_key_accepts_only_the_canonical_form() -> None:
    value = uuid.UUID("12345678-1234-4234-8234-123456789abc")
    assert parse_uuid_key(str(value)) == value
    for spelling in (
        str(value).upper(),
        value.hex,
        f"{{{value}}}",
        f"urn:uuid:{value}",
        f" {value}",
        "not-a-uuid",
    ):
        with pytest.raises(InvalidCursorError):
            parse_uuid_key(spelling)
