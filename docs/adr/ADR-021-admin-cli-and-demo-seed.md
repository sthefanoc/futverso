# ADR-021: Admin CLI and the synthetic demo seed

- Status: Accepted
- Date: 2026-12-23

## Context

Stage 02 built the write services (catalog, `publish_release`, provenance, point
adjustments) but left every write path internal: the public API is read-only
([02-domain.md](../02-domain.md), "API pública read-only inicialmente"). Operators still
need to import a regulation's ruleset, check a season's structure (ADR-017 defers that
check), record a reviewed club mapping (ADR-018) and publish a sanction (ADR-019). The web
app, the read API and the Compose stack also need data to show, and no third-party data
may be stored before the Stage 03 licence gate.

## Decision

- **One CLI, no write API.** `python -m futverso.cli.admin` with `import-rules`,
  `validate-rules`, `map-club`, `add-adjustment` and `seed-demo` (argparse, an `async run()`
  behind a sync `main()`, like `worker_smoke`). The CLI calls the module services for
  writes and the `public` facades for natural-key lookups (slug, label, sequence), so
  modules keep owning their tables (architecture §3).
- **Audited.** `--actor` is a handle in the `dataset_release.created_by` format
  (`^[a-z][a-z0-9._:-]{0,79}$`); releases record it as `created_by`, mappings as
  `proposed_by`/`reviewed_by`. Every parsed run prints one JSON object on stdout and one
  JSON audit line on stderr (`command`, `actor`, `dry_run`, `outcome`, `exit_code`,
  `duration_ms`, added to `core/logging.EXTRA_FIELDS`). Messages are the services' fixed
  texts: no submitted value or database message is echoed.
- **Exit codes.** 0 ok, 1 rejected (domain rule, unknown reference, structure issues),
  2 bad usage, 3 environment (database unreachable: only the exception type is reported;
  seed refused).
- **Dry run.** The services commit; with `--dry-run` they commit into savepoints of one
  outer transaction (`join_transaction_mode="create_savepoint"`), then
  `SET CONSTRAINTS ALL IMMEDIATE` runs the deferred checks (match projection) and the
  outer transaction is rolled back. A dry run therefore fails exactly where a real run
  would, and keeps nothing.
- **Rules files.** A JSON envelope (`competition`, `version`, `regulation_uri`,
  `effective_from`, `config`) validated with Pydantic before `parse_ruleset_config`;
  at most 1 MB; errors list locations and messages, never values. `import-rules` relies on
  `register_ruleset`'s idempotency (same version and content: no-op; different content:
  `VERSION_CONFLICT`).
- **Demo seed.** `futverso.seed` holds a pure plan (`plan.py`) and its loader (`demo.py`):
  28 invented clubs (two homonyms), a 20-club 2031 edition (380 matches) and a 24-club 2032
  edition (552 matches) with a two-legged playoff decided on penalties after extra time,
  date-only fixtures, a postponed and rescheduled match, a score correction, an awarded
  match, an amended and a revoked sanction: 12 dataset releases, 1,871 revisions, 4
  adjustments and 12 outbox events. Results come from `random.Random` seeded with the
  edition and slot, so the data is the same on every machine.
  - **Fictional only.** Country `ZZ`, states `AA`–`DD`, `.example` URLs; one synthetic
    source (`futverso-demo`, approved on registration, ADR-018) whose records every change
    names. Tests check every stored country and URL.
  - **Idempotent.** Catalog rows are looked up by natural key before they are created;
    each release carries its step name in its note (`seed-demo: <step>`, the ledger), so a
    second run publishes nothing. A session-level advisory lock
    (`hashtextextended('futverso.seed-demo', 0)`) serializes concurrent runs.
  - **Refusals.** Only with `APP_ENV` `local` or `test`; refused when the `futverso-demo`
    source exists and is not an approved synthetic source.
  - **Wiring.** `make seed-demo` (host, `SEED_ARGS=--dry-run`) and three
    `compose-smoke` checks: seed (12 releases), `GET /api/v1/matches` through the web proxy
    (`dataset_version` 12) and a second run with no release.

## Owner decisions (approved by the owner on 2026-12-23)

1. `source_refs` on the match resource is deferred to Stage 03 (first real sources).
2. The demo seed runs only in `local` and `test`.
3. `awarded → finished` stays allowed outside corrections for now; a short Stage 03/04
   task makes it correction-only (recorded as owner-approved debt).
4. Stage 03 starts with synthetic adapters; the licence gate is decided before the first
   real import.

## Consequences

- Operators have one audited path for rulesets, mappings and sanctions; there is still no
  authentication: whoever can run the CLI with `DATABASE_URL` can write. Deployed
  environments need least-privilege roles first (progress doc debt).
- The seed's ordering for relegation and the playoff (points, goal difference, goals for,
  slug) is a seed-only approximation, not the ruleset's tie-breakers (Stage 04).
- A mapping left `proposed` by an interrupted seed is not confirmed by a later run; it
  waits for review (`map-club` or Stage 03 tooling).
- The seed takes about 15 s on a local PostgreSQL (about 1,900 `publish_release` changes,
  each validated); a second run about 1.5 s.

## Alternatives considered

- **Admin HTTP endpoints:** rejected for now: the public API stays read-only and there is
  no authentication or role model yet (Stage 08).
- **SQL fixtures or `COPY`:** faster, but they bypass the services, the licence gate, the
  outbox and the checksums the seed is meant to exercise.
- **Typer/Click:** not needed; argparse keeps the dependency set unchanged.
