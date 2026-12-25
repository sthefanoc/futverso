"""Application settings loaded from the process environment.

Settings never read a ``.env`` file implicitly: the Makefile (or the container runtime)
is responsible for exporting variables into the process environment.
"""

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

AppEnv = Literal["local", "test", "staging", "production"]

_ASYNC_DRIVER_SCHEME = "postgresql+psycopg"
_ACCEPTED_SCHEMES = frozenset({"postgres", "postgresql", _ASYNC_DRIVER_SCHEME})
_LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_DOCS_ENABLED_BY_DEFAULT: frozenset[AppEnv] = frozenset({"local", "test"})
MAX_SYNC_SCOPES = 20
# Before the licence gate (G1) the HTTP harness may only reach RFC 2606 ``.example`` hosts
# (ADR-028); plain ``http`` only in the local and test environments (the fictional feed).
_EXAMPLE_HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){0,8}example$")
_PLAIN_HTTP_ENVS: frozenset[AppEnv] = frozenset({"local", "test"})


class ScheduledScope(BaseModel):
    """One scope the scheduled ingestion sync covers (ADR-027): a synthetic source's slug,
    its season reference and a plain ``.csv`` name inside the feed directory."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    source: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=80)
    season_ref: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,110}$")
    file: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.csv$")


def normalize_database_url(raw: str) -> str:
    """Return ``raw`` with its scheme normalized to the async psycopg driver.

    ``postgres://`` and ``postgresql://`` are rewritten to ``postgresql+psycopg://``.
    Any other scheme is rejected. The error message never contains the URL itself,
    because it may embed a password.
    """
    scheme, separator, rest = raw.partition("://")
    if not separator or scheme.lower() not in _ACCEPTED_SCHEMES or not rest:
        msg = (
            "database URL must use the postgresql+psycopg:// scheme "
            "(postgres:// and postgresql:// are normalized automatically)"
        )
        raise ValueError(msg)
    return f"{_ASYNC_DRIVER_SCHEME}://{rest}"


def sanitize_commit_sha(value: str | None) -> str:
    """Return ``value`` when it looks like a lowercase hex git SHA, otherwise ``"unknown"``."""
    if value is not None and _COMMIT_SHA_RE.fullmatch(value):
        return value
    return "unknown"


class Settings(BaseSettings):
    """Runtime configuration. Field names match the documented environment variables."""

    # hide_input_in_errors keeps raw values (which may embed passwords) out of
    # ValidationError messages raised at startup.
    model_config = SettingsConfigDict(
        env_file=None, extra="ignore", case_sensitive=True, hide_input_in_errors=True
    )

    APP_ENV: AppEnv = "local"
    DATABASE_URL: SecretStr
    MIGRATION_DATABASE_URL: SecretStr | None = None
    REDIS_URL: SecretStr = SecretStr("redis://localhost:6379/0")
    LOG_LEVEL: str = "INFO"
    ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = Field(default_factory=list[str])
    WEB_BASE_URL: str = "http://localhost:3000"
    API_DOCS_ENABLED: bool | None = None
    READINESS_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0, le=10)
    GIT_COMMIT_SHA: str | None = None
    # Interval of the Celery beat heartbeat entry (futverso.system.heartbeat), in seconds.
    WORKER_HEARTBEAT_SECONDS: float = Field(default=300, ge=5, le=86400)
    # Directory the admin CLI's ``ingest sync`` reads feed files from (absolute, existing).
    # Unset: the packaged fictional feeds (futverso/seed/ingestion).
    INGEST_FILES_DIR: Path | None = None
    # Scheduled ingestion sync (ADR-027). Off by default; enabling it needs scopes.
    INGEST_SCHEDULE_ENABLED: bool = False
    INGEST_SYNC_SCOPES: list[ScheduledScope] = Field(
        default_factory=list[ScheduledScope], max_length=MAX_SYNC_SCOPES
    )
    INGEST_SYNC_INTERVAL_SECONDS: float = Field(default=900, ge=60, le=86400)
    INGEST_SYNC_MAX_RETRIES: int = Field(default=3, ge=0, le=10)
    # HTTP ingestion harness (ADR-028). Unset: no HTTP provider. Kept out of ``repr``.
    INGEST_HTTP_BASE_URL: str | None = Field(default=None, repr=False)
    INGEST_HTTP_ALLOWED_HOSTS: Annotated[list[str], NoDecode] = Field(
        default_factory=list[str], max_length=10, repr=False
    )
    INGEST_HTTP_API_KEY: SecretStr | None = None
    INGEST_HTTP_API_KEY_HEADER: str = Field(
        default="X-Api-Key", pattern=r"^[A-Za-z][A-Za-z0-9-]{0,63}$"
    )
    INGEST_HTTP_TIMEOUT_SECONDS: float = Field(default=10, gt=0, le=60)
    INGEST_HTTP_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=5)
    INGEST_HTTP_MAX_RETRY_WAIT_SECONDS: float = Field(default=30, ge=0, le=120)
    INGEST_HTTP_MIN_INTERVAL_SECONDS: float = Field(default=1.0, ge=0, le=60)
    INGEST_HTTP_MAX_REQUESTS: int = Field(default=500, ge=1, le=100_000)
    INGEST_HTTP_MAX_RESPONSE_BYTES: int = Field(
        default=5 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024
    )

    @field_validator("DATABASE_URL", "MIGRATION_DATABASE_URL", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: object) -> object:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            return SecretStr(normalize_database_url(value.strip()))
        return value

    @field_validator("INGEST_FILES_DIR", mode="before")
    @classmethod
    def _validate_ingest_dir(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, str | Path):
            path = Path(value)
            if not path.is_absolute() or not path.is_dir():
                msg = "INGEST_FILES_DIR must be an absolute path to an existing directory"
                raise ValueError(msg)
            return path
        return value

    @field_validator("INGEST_SYNC_SCOPES")
    @classmethod
    def _unique_scopes(cls, value: list[ScheduledScope]) -> list[ScheduledScope]:
        if len({(scope.source, scope.season_ref) for scope in value}) != len(value):
            msg = "INGEST_SYNC_SCOPES lists a source and season reference more than once"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _schedule_needs_scopes(self) -> "Settings":
        if self.INGEST_SCHEDULE_ENABLED and not self.INGEST_SYNC_SCOPES:
            msg = (
                "INGEST_SYNC_SCOPES must list at least one scope when "
                "INGEST_SCHEDULE_ENABLED is true"
            )
            raise ValueError(msg)
        return self

    @field_validator("INGEST_HTTP_BASE_URL", "INGEST_HTTP_API_KEY", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("INGEST_HTTP_ALLOWED_HOSTS", mode="before")
    @classmethod
    def _parse_allowed_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            value = [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("INGEST_HTTP_ALLOWED_HOSTS")
    @classmethod
    def _example_hosts_only(cls, value: list[str]) -> list[str]:
        if any(_EXAMPLE_HOST_RE.fullmatch(host) is None for host in value):
            msg = (
                "INGEST_HTTP_ALLOWED_HOSTS may list only lowercase .example host names "
                "before the licence gate (G1)"
            )
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _http_base_url_is_allowed(self) -> "Settings":
        """The base URL: absolute, no userinfo, query or fragment, an allowed host, https
        (or http in local and test). Messages never contain the URL."""
        if self.INGEST_HTTP_BASE_URL is None:
            return self
        msg = (
            "INGEST_HTTP_BASE_URL must be an https URL (http only in local and test) on a host "
            "of INGEST_HTTP_ALLOWED_HOSTS, without credentials, query or fragment"
        )
        try:
            url = urlsplit(self.INGEST_HTTP_BASE_URL)
            _ = url.port  # raises on an invalid port
        except ValueError:
            raise ValueError(msg) from None
        schemes = {"https", "http"} if self.APP_ENV in _PLAIN_HTTP_ENVS else {"https"}
        if (
            url.scheme not in schemes
            or url.hostname not in self.INGEST_HTTP_ALLOWED_HOSTS
            or "@" in url.netloc
            or url.query
            or url.fragment
            or "?" in self.INGEST_HTTP_BASE_URL
            or "#" in self.INGEST_HTTP_BASE_URL
        ):
            raise ValueError(msg)
        return self

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _validate_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            level = value.strip().upper()
            if level not in _LOG_LEVELS:
                msg = f"LOG_LEVEL must be one of {', '.join(sorted(_LOG_LEVELS))}"
                raise ValueError(msg)
            return level
        return value

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _parse_allowed_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = [item.strip() for item in value.split(",")]
        if isinstance(value, list):
            origins = [str(item).strip().rstrip("/") for item in value if str(item).strip()]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            if "*" in origins:
                msg = "ALLOWED_ORIGINS must list explicit origins; '*' is not allowed"
                raise ValueError(msg)
            return origins
        return value

    @field_validator("GIT_COMMIT_SHA", mode="before")
    @classmethod
    def _strip_commit(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @property
    def docs_enabled(self) -> bool:
        """Whether ``/docs`` and ``/redoc`` are served.

        An explicit ``API_DOCS_ENABLED`` wins; otherwise docs are enabled only for the
        ``local`` and ``test`` environments.
        """
        if self.API_DOCS_ENABLED is not None:
            return self.API_DOCS_ENABLED
        return self.APP_ENV in _DOCS_ENABLED_BY_DEFAULT

    @property
    def log_level_number(self) -> int:
        """Numeric stdlib logging level for ``LOG_LEVEL``."""
        return logging.getLevelNamesMapping()[self.LOG_LEVEL]

    @property
    def commit_sha(self) -> str:
        """Validated git commit SHA or ``"unknown"``."""
        return sanitize_commit_sha(self.GIT_COMMIT_SHA)

    @property
    def migration_database_url(self) -> SecretStr:
        """URL used by Alembic: ``MIGRATION_DATABASE_URL`` falling back to ``DATABASE_URL``."""
        return self.MIGRATION_DATABASE_URL or self.DATABASE_URL


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return process-wide settings loaded from the environment (cached)."""
    return Settings()  # pyright: ignore[reportCallIssue]  # values come from the environment
