---
title: "Two fictional seasons through the front door: an admin CLI and a seed that uses it"
slug: admin-cli-and-demo-seed
date: 2026-12-23
tags: [python, argparse, sqlalchemy, postgresql, test-data, idempotency]
summary: "How Futverso got an audited admin CLI with a real dry run (savepoints plus SET CONSTRAINTS ALL IMMEDIATE), and a deterministic, idempotent demo seed of 934 fictional matches that goes through the same services, licence gate and outbox as real data will."
status: draft
---

# Two fictional seasons through the front door: an admin CLI and a seed that uses it

## Context

By the end of Stage 02 Futverso had a careful write path: rulesets validated and frozen,
match revisions published in numbered dataset releases, a licence gate on every source,
point adjustments that supersede instead of overwrite, and one outbox event per release.
None of it was reachable. The public API is read-only on purpose, so there was no way for
an operator to import a regulation or record a sanction, and no data for the web app or
the read API to show.

Real football data is not an option yet either: nothing third-party is stored before the
Stage 03 licence review. Task 02.5a closes both gaps with one tool.

## The problem

Two needs that look different:

1. **Operators** need a small, audited set of commands: import a ruleset file, check a
   season's structure, record a reviewed club mapping, publish an adjustment.
2. **Developers and the CI smoke test** need a realistic dataset: two editions of
   different sizes, a knockout tie decided on penalties, postponements, corrections and
   sanctions, so that every corner of the model has data.

The tempting answer to the second is a SQL fixture. It would be fast and it would prove
nothing: it would bypass the validation, the checksums, the licence gate and the outbox,
which are exactly the parts worth exercising.

## The solution

### One CLI over the services

`python -m futverso.cli.admin` has five commands: `import-rules`, `validate-rules`,
`map-club`, `add-adjustment` and `seed-demo`. Each write goes through a module service;
natural-key lookups (a competition slug, a season label, a round sequence) go through the
modules' `public` read facades. The CLI owns no table.

Every run is audited twice. `--actor cli:alice` ends up in `dataset_release.created_by`
or `external_mapping.reviewed_by`, and every parsed run writes one JSON line to stderr:

```json
{"message": "admin command", "command": "add-adjustment", "actor": "cli:alice",
 "dry_run": false, "outcome": "ok", "exit_code": 0, "duration_ms": 41.2}
```

Stdout carries exactly one JSON object, so scripts can parse it, and the exit code says
what kind of failure happened: 1 for a rejected change, 2 for bad usage, 3 for the
environment (the database is down, or the seed refused to run).

### A dry run that fails where the real run would

The services commit their own transactions. A naive dry run (do the work, then roll
back) cannot wrap them. And the match table has a deferred check: a match points to its
current revision, which is inserted after it, so PostgreSQL checks the pointer at
`COMMIT`. A dry run that never commits never runs that check.

The CLI binds the session to one connection that already has an outer transaction, with
SQLAlchemy's `join_transaction_mode="create_savepoint"`. Each service's `commit()` now
releases a savepoint. At the end:

```python
await connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
await connection.rollback()
```

Switching the constraints to immediate makes PostgreSQL check everything that was
deferred, at that moment. If the pointer were wrong, the dry run would fail exactly as the
real commit would. Then the outer rollback discards everything.

### A seed that is just another client

`futverso.seed` has two halves:

- `plan.py` is pure data. It holds 28 invented clubs, among them two different clubs both
  called "Esporte Clube Lumiara". It builds a 20-club 2031 edition and a 24-club 2032
  edition with the circle method, and decides the 2032 playoff between third and fourth.
  Results come from `random.Random(f"{edition}/{slot}")`, which is stable across
  platforms and Python versions, so every machine gets the same 934 matches.
- `demo.py` feeds the plan through the services in twelve dataset releases: fixtures,
  two batches of results, a postponed match that is rescheduled and then played, a
  sanction that is amended, a score correction, an awarded match, a sanction revoked on
  appeal, and a playoff decided 4–3 on penalties after extra time.

Every change names a source record of one synthetic source. That source is approved on
registration, because there is no third-party licence to review. So the seed also passes
through the licence gate.

### Idempotent by construction

A second run must write nothing, and an interrupted run must be able to finish. Three
mechanisms make that work:

- Catalog rows are looked up by natural key before they are created.
- Each release carries its step name in its note (`seed-demo: 2031-correction`). The
  seed reads these notes as a ledger and skips the steps already published. Slots on
  matches and adjustments make a replayed fixture a no-op anyway.
- A session-level advisory lock serializes concurrent seeds. The test runs two at once:
  one publishes twelve releases, the other waits and then skips all twelve.

It also refuses to run anywhere it should not: only with `APP_ENV` set to `local` or
`test`, and never over a `futverso-demo` source that is not synthetic.

## Trade-offs

- **Speed.** The seed takes about 15 seconds locally, because each of the roughly 1,900
  changes is validated against its stage's rules. A `COPY` would take under a second and
  validate nothing.
- **A seed-only ranking.** Choosing who is relegated, and who plays the playoff, needs a
  table. The seed sorts by points, goal difference, goals for and slug. That is not the
  ruleset's tie-breakers; standings are Stage 04's job, and the docstring says so.
- **No authentication.** Anyone who can run the CLI with a `DATABASE_URL` can write.
  That is acceptable locally and must change before a shared environment exists, with
  database roles that cannot update or delete history.

## Lessons

- A dry run is only honest if it reaches the same checks as the commit. Deferred
  constraints are easy to forget, and `SET CONSTRAINTS ALL IMMEDIATE` is the one-line way
  to reach them.
- Test data that goes through the front door is also a test: the first seed run checked
  every service, the licence gate and the outbox at once.
- An append-only model is a natural home for an idempotency ledger. A release is never
  rewritten, so its note says, permanently, that a step happened.

## Next steps

- 02.5b closes Stage 02: the consolidated ERD, the "Modeling football competitions beyond
  a 38-round league" article and the acceptance checklist.
- Stage 03 starts with synthetic adapters. The licence gate is decided before the first
  real import.
