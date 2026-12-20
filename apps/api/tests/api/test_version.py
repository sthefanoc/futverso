import pytest

from futverso import __version__
from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client


@pytest.mark.parametrize(
    ("commit", "expected"),
    [(None, "unknown"), ("0a1b2c3d", "0a1b2c3d"), ("<script>", "unknown")],
)
async def test_version(make_settings: SettingsFactory, commit: str | None, expected: str) -> None:
    app = create_app(make_settings(GIT_COMMIT_SHA=commit), configure_logs=False)
    async with running_client(app) as client:
        response = await client.get("/api/v1/version")
    assert response.status_code == 200
    assert response.json() == {
        "service": "futverso-api",
        "version": __version__,
        "commit": expected,
    }
    assert __version__ == "0.1.0"
