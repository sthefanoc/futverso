"""The real (non-synthetic) HTTP sources the ingestion may reach (ADR-031).

``INGEST_HTTP_*`` stays limited to ``.example`` hosts (ADR-028). A real source's host and
path prefix are code constants here instead, and are used only for that one slug on an
approved, non-synthetic source (``service.ensure_ingestible``). The commit pin is a CLI
flag (``--pin``), never a setting, so the audit line shows it. No database access here.
"""

import re
from dataclasses import dataclass
from datetime import timedelta

import httpx

from futverso.core.config import Settings
from futverso.modules.ingestion.http_client import HttpPolicy

OPENFOOTBALL_SLUG = "openfootball-football-json"
PIN = re.compile(r"[0-9a-f]{40}")
CONTACT_URL = "https://github.com/sthefanoc/futverso"
MAX_SEASONS_PER_RUN = 4


@dataclass(frozen=True, slots=True)
class PinnedHost:
    """One https host and the path prefix a commit pin is appended to."""

    host: str
    prefix: str
    min_fetch_interval: timedelta


REAL_SOURCES: dict[str, PinnedHost] = {
    OPENFOOTBALL_SLUG: PinnedHost(
        host="raw.githubusercontent.com",
        prefix="/openfootball/football.json/",
        min_fetch_interval=timedelta(days=1),
    ),
}


def user_agent(settings: Settings) -> str:
    """``futverso-ingestion/<commit or dev> (+<contact>)`` (decision N11)."""
    commit = settings.commit_sha
    return f"futverso-ingestion/{'dev' if commit == 'unknown' else commit} (+{CONTACT_URL})"


def pinned_policy(settings: Settings, slug: str, pin: str, *, seasons: int) -> HttpPolicy:
    """The policy of a real source at commit ``pin``: one host, one path prefix, https
    whatever ``APP_ENV``, one attempt and one request per planned season (N8)."""
    target = REAL_SOURCES.get(slug)
    if target is None:
        raise ValueError("not a real source")
    if PIN.fullmatch(pin) is None:
        raise ValueError("invalid pin")
    if not 1 <= seasons <= MAX_SEASONS_PER_RUN:
        raise ValueError("invalid season count")
    prefix = f"{target.prefix}{pin}/"
    return HttpPolicy(
        base_url=httpx.URL(f"https://{target.host}{prefix}"),
        allowed_hosts=frozenset({target.host}),
        allowed_path_prefix=prefix,
        allow_http=False,
        timeout_s=15.0,
        deadline_s=45.0,
        max_attempts=1,
        min_interval_s=1.0,
        max_requests=seasons,
        max_response_bytes=2 * 1024 * 1024,
        accepted_media_types=frozenset({"application/json", "text/plain"}),
        user_agent=user_agent(settings),
    )
