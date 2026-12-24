---
title: "An operator's console for ingestion: sync, report, map, reconcile, without tracebacks or leaked paths"
slug: ingestion-admin-cli
date: 2026-12-24
tags: [python, cli, argparse, ingestion, security]
summary: "How Futverso's admin CLI lets an operator stage a fictional feed, see what blocks it, map the missing keys and reconcile again, while refusing files outside one directory and never printing a path, a value or a traceback."
status: draft
---

# An operator's console for ingestion: sync, report, map, reconcile, without tracebacks or leaked paths

## Context

Tasks 03.1 and 03.3a built the ingestion engine: a provider contract, staged records, and
a reconciliation that resolves every reference only through reviewed mappings and
quarantines the rest ([ADR-022](../adr/ADR-022-ingestion-contract-runs-and-staging.md),
[ADR-023](../adr/ADR-023-reconciliation-and-quarantine.md)). All of it was reachable only
from Python. Task 03.3b gives operators the commands to drive it, on the admin CLI that
already imports rulesets and seeds the demo
([ADR-021](../adr/ADR-021-admin-cli-and-demo-seed.md)). Everything here runs on
fictional data: only synthetic sources can be ingested until the Stage 03 licence gate.

## The problem

Three things had to hold besides "the commands work":

1. **The loop must close from the CLI alone.** An operator syncs a feed, learns which keys
   block it, maps them, and reconciles again, without SQL.
2. **The file argument is an attack surface.** `ingest sync FILE` opens a file on the API
   host. It must not read arbitrary files, and its errors must not reveal which paths
   exist.
3. **Failures must not leak.** Until now an unexpected exception printed a Python
   traceback, and a traceback can quote a database URL or a row's values.

The planning pass also found two blockers in the code that 03.3a had merged:

- **Sync could not run under the CLI.** The ingestion lock refused any session not bound
  to an engine, but the CLI binds sessions to one connection (so that `--dry-run` can
  wrap everything in a transaction it rolls back).
- **A mapping that was only proposed could never be confirmed.** Running `map-club
  --confirm` again failed with `MAPPING_CONFLICT`.

## Alternatives

- **A generic `map --entity season ...` command.** It is fewer lines, but each entity
  needs different flags to name its canonical side (a season is `COMPETITION/LABEL`, a
  round is a season, a stage and a sequence). Explicit `map-season`, `map-stage`,
  `map-round`, `map-venue` and `map-match` let argparse validate each one, and all of
  them share a single handler.
- **Accepting any readable path, or rejecting only `..`.** Matching on strings misses
  symlinks and absolute paths. Resolving the path first and then checking containment
  covers all three.
- **Printing a different error for each path refusal (missing, outside, not a file).**
  That is friendlier, but it turns the command into a probe for which files exist. A
  single fixed error that never echoes the path gives nothing away.

## Implementation

`ingest` is a nested argparse group (`ingest sync`, `reconcile`, `report`,
`resolve-issue`). The audit line names commands in full, for example
`"command": "ingest sync"`.

**Feed files.** The file is resolved inside one directory, `INGEST_FILES_DIR`. The
setting must be an absolute path to an existing directory; by default it is the packaged
fictional feeds. The check runs before any database connection:

```python
def resolve_feed(raw: str, root: Path) -> Path:
    resolved: Path | None = None
    try:
        base = root.resolve(strict=True)
        candidate = Path(raw)
        found = (candidate if candidate.is_absolute() else base / candidate).resolve(strict=True)
        if found.is_relative_to(base) and found.is_file() and found.suffix == ".csv":
            resolved = found
    except (OSError, RuntimeError, ValueError):
        resolved = None
    if resolved is None:
        raise CommandError("FILE_NOT_ALLOWED", _FILE_NOT_ALLOWED)
    return resolved
```

Relative paths are relative to the root, never to the working directory.

**The lock fix** is three lines. A session bound to a connection takes the advisory lock
from that connection's engine, on a connection of its own, as before:

```python
bind = session.bind
engine = bind.engine if isinstance(bind, AsyncConnection) else bind
```

**Idempotent mappings.** Running `map-*` again with the same target returns the existing
mapping (`created: false`). With `--confirm` it also confirms a mapping that was only
proposed. A different target for the same key is still `MAPPING_CONFLICT`.
`review-mapping ID --decision confirm|reject` reviews a mapping by its id.

**The last resort.** `run()` ends with two more handlers. Invalid settings exit 3 with
`SETTINGS_INVALID` (their message may quote `DATABASE_URL`). Any other exception exits 3
with `INTERNAL_ERROR` and the fixed text "An unexpected error occurred.". Neither prints
the exception's message. The audit line on stderr records only the exception's type:

```json
{"ok": false, "command": "ingest reconcile", "dry_run": false,
 "error": {"code": "INTERNAL_ERROR", "detail": "An unexpected error occurred."}}
```

**The operator's loop**, as the integration test runs it. Every step is a CLI call:

1. `ingest sync synthetic-league-2033.csv` stages 30 records, and all 30 come back
   `unresolved`.
2. `ingest report` lists 24 unmapped keys: 1 season, 1 stage, 10 rounds, 6 clubs and 6
   venues, each with the number of records it blocks.
3. One `map-* --confirm` per key.
4. `ingest reconcile` gives 30 `new` records and resolves the 30 issues.
5. `ingest report` shows `{"new": 30}` and no open issues.

## Tests

- **Unit tests, with no database** (`tests/unit/test_ingest_cli.py`):
  - 12 usage cases.
  - Seven refused paths, each containing a marker: absolute outside the root, a `..`
    escape, a symlink out of the root, a missing file, a non-`.csv` file, a directory
    and an embedded NUL. Each must exit 1 with `FILE_NOT_ALLOWED`, without the marker on
    stdout or stderr.
  - The `INGEST_FILES_DIR` validation.
  - The last resort, with a `RuntimeError` whose message holds a fake `.invalid` URL: no
    traceback, no message, no URL.
  - Invalid settings.
- **Integration tests on PostgreSQL** (`tests/integration/admin/test_ingest_commands.py`):
  - The CLI-only loop above, including a re-sync that stages nothing.
  - A dry-run sync that leaves every table unchanged.
  - A 250-row feed stopped by `--max-pages 1` (200 staged). It fails to resume once the
    file has changed (`SOURCE_ERROR`, `INVALID_CURSOR`, the run id and `has_cursor`
    printed), then resumes to 250 once the file is restored.
  - Issue resolution, including resolving twice, a blank note and an unknown id.
  - Mapping idempotency, review and every unknown-reference error.
  - Sync refusals: an unknown source and a non-synthetic one.
- **Compose smoke test.** After the demo seed, it runs four steps against the packaged
  6-row feed:
  - `ingest sync`: 6 staged and 6 unresolved;
  - `ingest report`: 6 open `UNRESOLVED_REFERENCES`;
  - a second sync: 0 staged, 6 unchanged;
  - a refusal of `/etc/hostname`.

  Locally the four steps took about 8 seconds, out of a 1 min 41 s smoke run.
- **Full suite** (local, PostgreSQL 16): 763 passed. Coverage is 99% in total and 100%
  for `cli/admin.py` and `cli/ingest.py`.

## Trade-offs

- The CLI still has no authentication. Whoever can run it with `DATABASE_URL` can write
  (an existing debt row, to be solved with roles before a deployed environment).
- A single error for every refused path makes a typo harder to diagnose. The operator
  sees `FILE_NOT_ALLOWED` and has to check the directory.
- `ingest sync` reconciles only when the run succeeded. A run stopped by `--max-pages` is
  printed without a reconciliation and resumed later.

## Next steps

Task 03.4 publishes what reconciliation approved: `ingest approve` turns `new` and
`changed` records into a dataset release with `cause=ingestion`, maps the matches it
creates, and exposes `source_refs` on the match API.
