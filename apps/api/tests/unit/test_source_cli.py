"""Argument parsing of the ``source`` admin commands (task 03.8a, ADR-030)."""

import pytest

from futverso.cli import admin, source
from futverso.modules.provenance.service import SourceUses

PURGE = ["source", "purge", "--source", "futverso-demo", "--actor", "cli:ops"]


def _rejected(*argv: str) -> None:
    with pytest.raises(SystemExit) as exc:
        admin.parse_args(list(argv))
    assert exc.value.code == 2


def test_uses_are_all_or_a_list_of_known_uses() -> None:
    review = ["source", "review", "--source", "fonte", "--status", "approved", "--note", "ok",
              "--reviewed-on", "2026-12-25", "--actor", "cli:ops"]  # fmt: skip
    args = admin.parse_args([*review, "--uses", "storage,display"])
    assert (args.command, args.uses) == ("source review", SourceUses(storage=True, display=True))
    everything = admin.parse_args([*review, "--uses", "all"]).uses
    assert everything == SourceUses(True, True, True, True, True, True)
    for uses in ("storage,storage", "storage,", "printing", ""):
        _rejected(*review, "--uses", uses)
    _rejected(*review[:-4], "--reviewed-on", "25/12/2026", "--actor", "cli:ops")
    _rejected(*review[:6], "--note", " ", *review[8:])


def test_times_need_a_zone_and_purge_needs_before() -> None:
    args = admin.parse_args([*PURGE, "--before", "2026-12-25T10:00:00+00:00", "--staged"])
    assert (args.command, args.raw, args.staged) == ("source purge", False, True)
    _rejected(*PURGE, "--before", "2026-12-25T10:00:00")
    _rejected(*PURGE, "--before", "ontem")
    _rejected(*PURGE)
    takedown = ["source", "takedown", "--source", "fonte", "--reason", "x", "--actor", "cli:ops"]
    _rejected(*takedown, "--effective-at", "2026-12-25")
    _rejected(*takedown, "--season", "sem-barra")
    _rejected(*takedown[:4], "--reason", "linha\noutra", *takedown[6:])
    _rejected("source", "register", "--slug", "fonte", "--name", "F", "--kind", "feed",
              "--actor", "cli:ops")  # fmt: skip
    _rejected("source", "register", "--slug", "fonte", "--name", "F", "--kind", "api",
              "--raw-retention-days", "-1", "--actor", "cli:ops")  # fmt: skip


def test_only_show_is_read_only() -> None:
    assert {"source show"} == source.READ_ONLY
    assert set(source.HANDLERS) == {
        f"source {name}" for name in ("register", "review", "purge", "takedown", "reinstate",
                                      "show")
    }  # fmt: skip
    assert admin.parse_args(["source", "show", "--source", "fonte"]).command == "source show"
