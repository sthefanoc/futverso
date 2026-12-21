import pytest
from pydantic import SecretStr, ValidationError

from futverso.core.config import Settings, get_settings, normalize_database_url, sanitize_commit_sha

PASSWORD = "hunter2-very-secret"  # noqa: S105 - fake value used to prove redaction


def _settings(**values: object) -> Settings:
    values.setdefault("DATABASE_URL", f"postgresql+psycopg://user:{PASSWORD}@db:5432/app")
    return Settings(**values)  # pyright: ignore[reportArgumentType]


def test_defaults() -> None:
    settings = _settings()
    assert settings.APP_ENV == "local"
    assert settings.LOG_LEVEL == "INFO"
    assert settings.ALLOWED_ORIGINS == []
    assert settings.WEB_BASE_URL == "http://localhost:3000"
    assert settings.READINESS_TIMEOUT_SECONDS == 2.0
    assert settings.REDIS_URL.get_secret_value() == "redis://localhost:6379/0"
    assert settings.MIGRATION_DATABASE_URL is None
    assert settings.commit_sha == "unknown"


def test_database_url_is_required() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings()  # pyright: ignore[reportCallIssue]


def test_reads_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@h:5432/d")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://a.test, http://b.test/")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    settings = get_settings()
    assert settings is get_settings()
    assert settings.APP_ENV == "staging"
    assert settings.DATABASE_URL.get_secret_value() == "postgresql+psycopg://u:p@h:5432/d"
    assert settings.ALLOWED_ORIGINS == ["http://a.test", "http://b.test"]
    assert settings.LOG_LEVEL == "DEBUG"


def test_does_not_read_dotenv_file(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # pyright: ignore[reportArgumentType]
    (tmp_path / ".env").write_text("DATABASE_URL=postgresql://u:p@h/d\n")  # pyright: ignore[reportOperatorIssue, reportUnknownMemberType]
    with pytest.raises(ValidationError):
        Settings()  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgres://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql+psycopg://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        f"mysql://u:{PASSWORD}@h/d",
        f"sqlite:///{PASSWORD}.db",
        f"postgresql+asyncpg://u:{PASSWORD}@h/d",
        "not a url",
        "postgresql://",
    ],
)
def test_rejects_unsupported_database_urls_without_leaking_secret(raw: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        _settings(DATABASE_URL=raw)
    assert PASSWORD not in str(excinfo.value)
    assert "postgresql+psycopg" in str(excinfo.value)


def test_migration_url_is_normalized_and_falls_back() -> None:
    assert _settings().migration_database_url.get_secret_value().endswith("@db:5432/app")
    settings = _settings(MIGRATION_DATABASE_URL="postgresql://owner:pw@db/app")
    assert (
        settings.migration_database_url.get_secret_value() == "postgresql+psycopg://owner:pw@db/app"
    )


def test_allowed_origins_parsing() -> None:
    assert _settings(ALLOWED_ORIGINS="").ALLOWED_ORIGINS == []
    assert _settings(ALLOWED_ORIGINS=" http://a.test ,,http://b.test ").ALLOWED_ORIGINS == [
        "http://a.test",
        "http://b.test",
    ]
    assert _settings(ALLOWED_ORIGINS=["http://c.test"]).ALLOWED_ORIGINS == ["http://c.test"]


@pytest.mark.parametrize("origins", ["*", "http://a.test,*"])
def test_wildcard_origin_rejected(origins: str) -> None:
    with pytest.raises(ValidationError, match="explicit origins"):
        _settings(ALLOWED_ORIGINS=origins)


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ValidationError, match="LOG_LEVEL"):
        _settings(LOG_LEVEL="verbose")


@pytest.mark.parametrize("timeout", [0, -1, 10.5])
def test_readiness_timeout_bounds(timeout: float) -> None:
    with pytest.raises(ValidationError, match="READINESS_TIMEOUT_SECONDS"):
        _settings(READINESS_TIMEOUT_SECONDS=timeout)


@pytest.mark.parametrize(
    ("app_env", "explicit", "expected"),
    [
        ("local", None, True),
        ("test", None, True),
        ("staging", None, False),
        ("production", None, False),
        ("production", True, True),
        ("local", False, False),
    ],
)
def test_docs_toggle(app_env: str, explicit: bool | None, expected: bool) -> None:
    assert _settings(APP_ENV=app_env, API_DOCS_ENABLED=explicit).docs_enabled is expected


def test_invalid_app_env_rejected() -> None:
    with pytest.raises(ValidationError, match="APP_ENV"):
        _settings(APP_ENV="dev")


def test_secrets_redacted_in_repr_and_str() -> None:
    settings = _settings(
        MIGRATION_DATABASE_URL=f"postgresql://owner:{PASSWORD}-m@db/app",
        REDIS_URL=SecretStr(f"redis://:{PASSWORD}-r@redis:6379/0"),
    )
    for rendered in (repr(settings), str(settings), settings.model_dump_json()):
        assert PASSWORD not in rendered


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "unknown"),
        ("", "unknown"),
        ("abc123", "unknown"),
        ("abc1234", "abc1234"),
        ("0123456789abcdef0123456789abcdef01234567", "0123456789abcdef0123456789abcdef01234567"),
        ("0123456789abcdef0123456789abcdef012345678", "unknown"),
        ("ABC1234", "unknown"),
        ("abc1234; rm -rf /", "unknown"),
    ],
)
def test_sanitize_commit_sha(value: str | None, expected: str) -> None:
    assert sanitize_commit_sha(value) == expected


def test_commit_sha_from_settings() -> None:
    assert _settings(GIT_COMMIT_SHA=" deadbeef ").commit_sha == "deadbeef"
    assert _settings(GIT_COMMIT_SHA="not-a-sha").commit_sha == "unknown"


def test_log_level_number() -> None:
    assert _settings(LOG_LEVEL="warning").log_level_number == 30
