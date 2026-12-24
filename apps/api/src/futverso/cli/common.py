"""Pieces the admin CLI's command groups share: exit codes, errors and argument types."""

import argparse
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.config import Settings

EXIT_OK, EXIT_REJECTED, EXIT_USAGE, EXIT_ENVIRONMENT = 0, 1, 2, 3
ACTOR = re.compile(r"^[a-z][a-z0-9._:-]{0,79}$")  # dataset_release.created_by
SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SEASON = re.compile(
    r"^(?P<competition>[a-z0-9]+(?:-[a-z0-9]+)*)/(?P<label>[0-9A-Za-z][0-9A-Za-z.-]*)$"
)

type Handler = Callable[[argparse.Namespace, AsyncSession, Settings], Awaitable[dict[str, Any]]]


class CommandError(Exception):
    """A rejection found by the CLI itself (an unknown slug, structure issues)."""

    def __init__(
        self, code: str, detail: str, exit_code: int = EXIT_REJECTED, **extra: object
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.exit_code = exit_code
        self.extra = extra


def pattern(regex: re.Pattern[str], what: str) -> Callable[[str], str]:
    def parse(raw: str) -> str:
        if not regex.fullmatch(raw):
            msg = f"not a valid {what}"
            raise argparse.ArgumentTypeError(msg)
        return raw

    return parse


def parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        msg = "not a valid UUID"
        raise argparse.ArgumentTypeError(msg) from None


def positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        msg = "not a positive integer"
        raise argparse.ArgumentTypeError(msg)
    return value


actor = pattern(ACTOR, "actor handle (lowercase, e.g. cli:alice)")
slug = pattern(SLUG, "slug")
season = pattern(SEASON, "COMPETITION/LABEL")
