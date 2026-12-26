"""HTTP harness settings (ADR-028): off by default, ``.example`` hosts only before G1, and
validation errors never echo a value."""

from typing import Any

import pytest
from pydantic import ValidationError

from futverso.core.config import Settings
from tests.conftest import SettingsFactory

HOST = "feed.futverso.example"


def test_off_by_default(make_settings: SettingsFactory) -> None:
    settings = make_settings()
    assert (settings.INGEST_HTTP_BASE_URL, settings.INGEST_HTTP_ALLOWED_HOSTS) == (None, [])
    assert (settings.INGEST_HTTP_API_KEY, settings.INGEST_HTTP_API_KEY_HEADER) == (
        None,
        "X-Api-Key",
    )


def test_parsed_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, make_settings: SettingsFactory
) -> None:
    monkeypatch.setenv("INGEST_HTTP_ALLOWED_HOSTS", f" {HOST} , example ,")
    monkeypatch.setenv("INGEST_HTTP_BASE_URL", f"https://{HOST}:8443/v1")
    monkeypatch.setenv("INGEST_HTTP_API_KEY", "fictional-key")
    settings = make_settings(APP_ENV="production")
    assert settings.INGEST_HTTP_ALLOWED_HOSTS == [HOST, "example"]
    assert settings.INGEST_HTTP_API_KEY is not None
    assert settings.INGEST_HTTP_API_KEY.get_secret_value() == "fictional-key"
    for text in (repr(settings), str(settings)):
        assert "fictional-key" not in text
        assert HOST not in text


def test_blank_values_are_unset(make_settings: SettingsFactory) -> None:
    settings = make_settings(
        INGEST_HTTP_BASE_URL=" ", INGEST_HTTP_API_KEY="", INGEST_HTTP_ALLOWED_HOSTS=""
    )
    assert (settings.INGEST_HTTP_BASE_URL, settings.INGEST_HTTP_API_KEY) == (None, None)


@pytest.mark.parametrize(
    "overrides",
    [
        {"INGEST_HTTP_ALLOWED_HOSTS": "api.zz-marker-football.org"},
        {"INGEST_HTTP_ALLOWED_HOSTS": f"{HOST},zz-marker.example.com"},
        {"INGEST_HTTP_ALLOWED_HOSTS": "Feed.ZZ-Marker.example"},
        {"INGEST_HTTP_ALLOWED_HOSTS": "zz-marker.example:8080"},
        {"INGEST_HTTP_ALLOWED_HOSTS": ",".join(f"h{n}.example" for n in range(11))},
        {"INGEST_HTTP_BASE_URL": "https://zz-marker.example/v1"},  # no allowed hosts
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": "https://zz-marker.example/"},
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": f"https://zz:marker@{HOST}/"},
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": f"https://{HOST}/?k=zz-marker"},
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": f"https://{HOST}/#zz-marker"},
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": f"https://{HOST}:zz-marker/"},
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": f"ftp://{HOST}/zz-marker"},
        {"INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": "/zz-marker/v1"},
        {"INGEST_HTTP_API_KEY_HEADER": "X Zz-Marker"},
        {"INGEST_HTTP_TIMEOUT_SECONDS": 0},
        {"INGEST_HTTP_MAX_ATTEMPTS": 6},
        {"INGEST_HTTP_MAX_RETRY_WAIT_SECONDS": 121},
        {"INGEST_HTTP_MIN_INTERVAL_SECONDS": -1},
        {"INGEST_HTTP_MAX_REQUESTS": 0},
        {"INGEST_HTTP_MAX_RESPONSE_BYTES": 1023},
    ],
)
def test_refused_without_echoing_the_value(
    make_settings: SettingsFactory, overrides: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError) as caught:
        make_settings(**overrides)
    assert "zz-marker" not in str(caught.value).lower()


@pytest.mark.parametrize(
    ("env", "accepted"),
    [("local", True), ("test", True), ("staging", False), ("production", False)],
)
def test_plain_http_only_in_local_and_test(
    make_settings: SettingsFactory, env: str, accepted: bool
) -> None:
    url = f"http://{HOST}:8080/v1"
    values = {"APP_ENV": env, "INGEST_HTTP_ALLOWED_HOSTS": HOST, "INGEST_HTTP_BASE_URL": url}
    if accepted:
        settings = make_settings(**values)
        assert settings.INGEST_HTTP_BASE_URL is not None
        assert settings.INGEST_HTTP_BASE_URL.startswith("http:")
    else:
        with pytest.raises(ValidationError):
            make_settings(**values)


def test_compose_blank_defaults_load_outside_local(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Compose ``api`` service's values (task 03.8c, ADR-015): blank ``INGEST_HTTP_*``
    and the default interval. The former defaults (the plain-http fictional feed) made the
    API refuse to start with any ``APP_ENV`` other than local or test."""
    compose = {
        "APP_ENV": "staging",
        "DATABASE_URL": "postgresql+psycopg://futverso:change-me@postgres:5432/futverso",
        "INGEST_HTTP_BASE_URL": "",
        "INGEST_HTTP_ALLOWED_HOSTS": "",
        "INGEST_HTTP_API_KEY": "",
        "INGEST_HTTP_MIN_INTERVAL_SECONDS": "1.0",
    }
    for name, value in compose.items():
        monkeypatch.setenv(name, value)
    settings = Settings()  # pyright: ignore[reportCallIssue] - read from the environment
    assert (settings.APP_ENV, settings.INGEST_HTTP_BASE_URL) == ("staging", None)
    assert (settings.INGEST_HTTP_ALLOWED_HOSTS, settings.INGEST_HTTP_API_KEY) == ([], None)

    monkeypatch.setenv("INGEST_HTTP_BASE_URL", f"http://{HOST}:8080/v1")  # the former default
    monkeypatch.setenv("INGEST_HTTP_ALLOWED_HOSTS", HOST)
    with pytest.raises(ValidationError):
        Settings()  # pyright: ignore[reportCallIssue]
