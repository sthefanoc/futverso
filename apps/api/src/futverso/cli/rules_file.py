"""The ruleset file read by ``import-rules`` and ``validate-rules`` (and the demo seed).

A JSON object with the competition slug, the ruleset version, its regulation URI, its
effective date and the v1 configuration::

    {"competition": "liga-ficticia-demo", "version": "2031",
     "regulation_uri": "https://regulations.example/...", "effective_from": "2031-01-01",
     "config": {"schema_version": 1, ...}}
"""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from futverso.core.errors import ValidationErrorItem
from futverso.modules.catalog.rules import SLUG_PATTERN, RulesetConfigV1, parse_ruleset_config

MAX_FILE_BYTES = 1_000_000


class RulesFileError(Exception):
    """The file cannot be read or does not match the envelope; never echoes its values."""

    def __init__(self, detail: str, errors: list[ValidationErrorItem] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.errors = errors or []


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    competition: Annotated[str, Field(pattern=SLUG_PATTERN, max_length=80)]
    version: Annotated[str, Field(pattern=r"^[a-z0-9]+([.-][a-z0-9]+)*$", max_length=32)]
    regulation_uri: Annotated[str, Field(pattern=r"^https://\S+$", max_length=500)]
    effective_from: date
    config: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RulesFile:
    competition: str
    version: str
    regulation_uri: str
    effective_from: date
    raw_config: dict[str, Any]
    config: RulesetConfigV1


def parse_rules_document(document: object) -> RulesFile:
    """Validate a decoded rules file: the envelope, then the configuration (v1).

    Raises:
        RulesFileError: the envelope is invalid.
        InvalidRulesetError: the configuration does not match ``RulesetConfigV1``.
    """
    try:
        envelope = _Envelope.model_validate(document)
    except ValidationError as exc:
        errors = [
            ValidationErrorItem(loc=list(error["loc"]), msg=error["msg"], type=error["type"])
            for error in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        raise RulesFileError("The rules file does not match the expected format.", errors) from None
    return RulesFile(
        competition=envelope.competition,
        version=envelope.version,
        regulation_uri=envelope.regulation_uri,
        effective_from=envelope.effective_from,
        raw_config=envelope.config,
        config=parse_ruleset_config(envelope.config),
    )


def load_rules_file(path: Path) -> RulesFile:
    """Read and validate ``path`` (UTF-8 JSON, at most 1 MB)."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise RulesFileError("The rules file cannot be read.") from None
    if len(raw) > MAX_FILE_BYTES:
        raise RulesFileError("The rules file is larger than 1 MB.")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RulesFileError("The rules file is not valid UTF-8 JSON.") from None
    return parse_rules_document(document)
