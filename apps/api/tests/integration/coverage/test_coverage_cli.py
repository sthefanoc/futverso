"""``coverage show`` and the coverage in ``ingest report`` and ``ingest approve`` (task
03.5a, ADR-026), through the admin CLI only. Fictional data only."""

import io
import json
from typing import Any

import pytest
from pydantic import SecretStr

from futverso.cli import admin
from futverso.core.config import Settings
from tests.integration.coverage.test_coverage_service import statements

SEASON = "liga-ficticia-demo/2033"
KEY = f"{SEASON}/pontos-corridos"
SCOPE = ["--source", "futverso-demo", "--season-ref", "2033"]
ACTOR = ["--actor", "cli:ops"]


@pytest.fixture
def cli(migrated_database_url: str, migrated_conninfo: str) -> Any:
    del migrated_conninfo  # requested for its truncate-after-test teardown
    settings = Settings(APP_ENV="test", DATABASE_URL=SecretStr(migrated_database_url))

    async def run(*argv: str, code: int = 0) -> dict[str, Any]:
        out = io.StringIO()
        got = await admin.run(admin.parse_args(argv), stdout=out, settings_factory=lambda: settings)
        body: dict[str, Any] = json.loads(out.getvalue())
        assert got == code, body
        return body

    return run


async def _map(cli: Any, command: str, *args: str) -> None:
    await cli(command, "--source", "futverso-demo", *args, "--confirm", *ACTOR)


def test_the_season_argument_is_validated() -> None:
    with pytest.raises(SystemExit) as exc:
        admin.parse_args(["coverage", "show", "--season", "not a season"])
    assert exc.value.code == 2
    args = admin.parse_args(["coverage", "show", "--season", SEASON])
    assert args.command == "coverage show"


async def test_coverage_through_the_cli(cli: Any) -> None:
    await cli("seed-demo")
    shown = await cli("coverage", "show", "--season", "liga-ficticia-demo/2031")
    assert (shown["command"], shown["dry_run"]) == ("coverage show", False)
    assert [r["code"] for r in shown["result"]["reasons"]] == ["NOT_CERTIFIED"]
    for season, code in (("liga-ficticia-demo/1999", "UNKNOWN_SEASON"),
                         ("liga-inexistente/2031", "UNKNOWN_COMPETITION")):  # fmt: skip
        failed = await cli("coverage", "show", "--season", season, code=1)
        assert failed["error"]["code"] == code

    # The 2033 feed: reconciled but not approved yet, then approved.
    await cli("ingest", "sync", "futverso-demo-feed-2033.csv", *SCOPE, *ACTOR)
    await _map(cli, "map-season", "--external-id", SEASON, "--season", SEASON)
    await _map(cli, "map-stage", "--external-id", KEY, "--season", SEASON,
               "--stage", "pontos-corridos")  # fmt: skip
    await _map(cli, "map-round", "--external-id", f"{KEY}/r01", "--season", SEASON,
               "--stage", "pontos-corridos", "--round", "1")  # fmt: skip
    await cli("ingest", "reconcile", *SCOPE, *ACTOR)
    [pending] = (await cli("ingest", "report", *SCOPE))["result"]["coverage"]
    assert pending["status"] == "partial"
    assert "UNPUBLISHED_RECORDS" in pending["reasons"]
    approved = (await cli("ingest", "approve", *SCOPE, *ACTOR))["result"]
    coverage = approved["seasons"][0]["coverage"]
    assert coverage["season_id"] == approved["seasons"][0]["season_id"]
    assert (coverage["status"], coverage["ready_for_certification"]) == ("partial", False)
    assert coverage["reasons"] == [
        "SEASON_NOT_COMPLETED",
        "FIXTURES_INCOMPLETE",
        "SCORES_INCOMPLETE",
        "NOT_CERTIFIED",
    ]
    assert (coverage["fixtures"]["observed_count"], coverage["scores"]["observed_count"]) == (
        10,
        0,
    )
    [reported] = (await cli("ingest", "report", *SCOPE))["result"]["coverage"]
    assert reported == coverage

    # Statements do not grow with the season: 10 matches (2033) and 380 (2031), each with
    # one linked scope.
    await _map(cli, "map-season", "--external-id", "liga-ficticia-demo/2031",
               "--season", "liga-ficticia-demo/2031")  # fmt: skip
    # A season key that names no valid scope links nothing.
    await _map(cli, "map-season", "--external-id", "chave-sem-temporada",
               "--season", "liga-ficticia-demo/2031")  # fmt: skip
    shown = await cli("coverage", "show", "--season", "liga-ficticia-demo/2031")
    assert [s["scope"] for s in shown["result"]["ingestion"]["scopes"]] == ["season:2031"]
    counts: dict[str, int] = {}
    for label in ("2033", "2031"):
        with statements() as seen:
            await cli("coverage", "show", "--season", f"liga-ficticia-demo/{label}")
        counts[label] = len(seen)
    print(f"\nstatements {counts}")  # recorded in the PR
    assert counts["2033"] == counts["2031"] <= 20

    # The 2032 feed with only its season mapped: its records are blocked by open errors.
    scope_2032 = ["--source", "futverso-demo", "--season-ref", "2032"]
    await cli("ingest", "sync", "futverso-demo-feed-2032.csv", *scope_2032, *ACTOR)
    assert (await cli("ingest", "report", *scope_2032))["result"]["coverage"] == []
    await _map(cli, "map-season", "--external-id", "liga-ficticia-demo/2032",
               "--season", "liga-ficticia-demo/2032")  # fmt: skip
    await cli("ingest", "reconcile", *scope_2032, *ACTOR)
    [blocked] = (await cli("ingest", "report", *scope_2032))["result"]["coverage"]
    assert (blocked["status"], blocked["reasons"][0]) == ("blocked", "OPEN_INGESTION_ERRORS")


def test_the_certification_arguments_are_validated() -> None:
    base = ["coverage", "certify", "--season", SEASON, *ACTOR]
    for extra in (
        ["--expect-report", "A" * 64, "--note", "ok"],  # uppercase
        ["--expect-report", "a" * 63, "--note", "ok"],
        ["--expect-report", "a" * 64, "--note", "   "],
        ["--expect-report", "a" * 64, "--note", "x" * 501],
        ["--note", "ok"],  # the checksum is required
    ):
        with pytest.raises(SystemExit) as exc:
            admin.parse_args([*base, *extra])
        assert exc.value.code == 2
    args = admin.parse_args([*base, "--expect-report", "a" * 64, "--note", "ok"])
    assert (args.command, args.expect_report) == ("coverage certify", "a" * 64)
    with pytest.raises(SystemExit):
        admin.parse_args(["coverage", "revoke", "--season", SEASON, "--note", "ok"])  # no actor


async def test_certify_lapse_and_revoke_through_the_cli(cli: Any) -> None:
    await cli("seed-demo")
    season = ["--season", "liga-ficticia-demo/2031"]
    checksum = (await cli("coverage", "show", *season))["result"]["report_checksum"]

    dry = await cli("coverage", "certify", *season, "--expect-report", checksum,
                    "--note", "Checked", *ACTOR, "--dry-run")  # fmt: skip
    assert (dry["dry_run"], dry["result"]["status"]) == (True, "complete")
    shown = (await cli("coverage", "show", *season))["result"]
    assert shown["certification"]["state"] == "none"  # the dry run kept nothing

    stale = await cli("coverage", "certify", *season, "--expect-report", "0" * 64,
                      "--note", "Checked", *ACTOR, code=1)  # fmt: skip
    assert stale["error"]["code"] == "REPORT_STALE"
    done = await cli("coverage", "certify", *season, "--expect-report", checksum,
                     "--note", "Checked", *ACTOR)  # fmt: skip
    assert (done["result"]["recorded"], done["result"]["already_certified"]) == (True, False)
    assert done["result"]["certification"]["actor"] == "cli:ops"
    again = await cli("coverage", "certify", *season, "--expect-report", checksum,
                      "--note", "Again", *ACTOR)  # fmt: skip
    assert again["result"]["already_certified"] is True
    shown = (await cli("coverage", "show", *season))["result"]
    assert (shown["status"], shown["reasons"]) == ("complete", [])

    # A new release of the season (a points deduction) lapses the certification.
    await cli("add-adjustment", "--competition", "liga-ficticia-demo", "--season", "2031",
              "--stage", "pontos-corridos", "--club", "crestolo-fc", "--points", "-3",
              "--reason", "Fictional", "--effective-on", "2031-05-01", *ACTOR)  # fmt: skip
    shown = (await cli("coverage", "show", *season))["result"]
    assert (shown["status"], shown["certification"]["state"]) == ("partial", "lapsed")
    assert shown["data_version"] > shown["certification"]["data_version"]
    assert shown["report_checksum"] != checksum

    revoked = await cli("coverage", "revoke", *season, "--note", "Data changed", *ACTOR)
    assert revoked["result"]["certification"]["state"] == "revoked"
    twice = await cli("coverage", "revoke", *season, "--note", "Again", *ACTOR, code=1)
    assert twice["error"]["code"] == "NOT_CERTIFIED"
    recertified = await cli("coverage", "certify", *season, "--expect-report",
                            shown["report_checksum"], "--note", "Rechecked", *ACTOR)  # fmt: skip
    assert recertified["result"]["certification"]["state"] == "certified"

    early = (await cli("coverage", "show", "--season", SEASON))["result"]["report_checksum"]
    not_ready = await cli("coverage", "certify", "--season", SEASON, "--expect-report", early,
                          "--note", "Too early", *ACTOR, code=1)  # fmt: skip
    assert not_ready["error"]["code"] == "COVERAGE_NOT_CERTIFIABLE"
    assert not_ready["reasons"] == [
        "SEASON_NOT_COMPLETED",
        "FIXTURES_INCOMPLETE",
        "SCORES_INCOMPLETE",
    ]
    unknown = await cli("coverage", "revoke", "--season", "liga-ficticia-demo/1999",
                        "--note", "x", *ACTOR, code=1)  # fmt: skip
    assert unknown["error"]["code"] == "UNKNOWN_SEASON"
