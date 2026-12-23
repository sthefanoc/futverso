"""Deterministic OpenAPI export.

Usage::

    python -m futverso.cli.openapi export [--output PATH] [--check]

The application is built from explicit placeholder settings: no environment variables,
no database connection and no lifespan are involved, so the output only depends on code.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, override

from pydantic import SecretStr
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from futverso.core.config import Settings
from futverso.main import create_app

# apps/api/openapi.json in a source checkout (src/futverso/cli/openapi.py -> apps/api).
# In a non-editable install (for example the container image) this path points into the
# virtual environment, so it is only used when a sibling pyproject.toml proves it is a checkout.
DEFAULT_OUTPUT = Path(__file__).resolve().parents[3] / "openapi.json"
_PLACEHOLDER_DATABASE_URL = "postgresql+psycopg://openapi:openapi@localhost:5432/openapi"


class _ExportSettings(Settings):
    """Settings that only accept explicit init values (environment is ignored)."""

    @classmethod
    @override
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def build_schema() -> dict[str, Any]:
    """Return the OpenAPI document of the application."""
    settings = _ExportSettings(APP_ENV="test", DATABASE_URL=SecretStr(_PLACEHOLDER_DATABASE_URL))
    return create_app(settings, configure_logs=False).openapi()


def render_schema(schema: dict[str, Any]) -> str:
    """Serialize ``schema`` deterministically (sorted keys, 2-space indent, final newline)."""
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def export(output: Path, *, check: bool) -> int:
    rendered = render_schema(build_schema())
    if check:
        current = output.read_text(encoding="utf-8") if output.exists() else None
        if current != rendered:
            print(
                f"{output} is out of date; run `make openapi` and commit the result.",
                file=sys.stderr,
            )
            return 1
        print(f"{output} is up to date.")
        return 0
    output.write_text(rendered, encoding="utf-8")
    print(f"Wrote {output}.")
    return 0


def default_output() -> Path | None:
    """Return ``DEFAULT_OUTPUT`` when running from a source checkout, else ``None``."""
    if (DEFAULT_OUTPUT.parent / "pyproject.toml").is_file():
        return DEFAULT_OUTPUT
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m futverso.cli.openapi")
    commands = parser.add_subparsers(dest="command", required=True)
    export_parser = commands.add_parser("export", help="Export the OpenAPI document.")
    export_parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination file (default: apps/api/openapi.json in a source checkout).",
    )
    export_parser.add_argument(
        "--check",
        action="store_true",
        help="Exit with status 1 if the file differs from the generated document.",
    )
    args = parser.parse_args(argv)
    output: Path | None = args.output if args.output is not None else default_output()
    check: bool = args.check
    if output is None:
        print("error: pass --output (not running from a source checkout).", file=sys.stderr)
        return 2
    return export(output, check=check)


if __name__ == "__main__":
    raise SystemExit(main())
