---
title: "Reconcile, don't guess: quarantining ingested football records until every reference is reviewed"
slug: reconciliation-and-quarantine
date: 2026-12-24
tags: [python, postgresql, sqlalchemy, ingestion, data-quality]
summary: "How Futverso decides, for each staged match record, whether it is new, changed, unchanged or must wait in quarantine, resolving references only through reviewed mappings and never by name, using fictional data only."
status: draft
---

# Reconcile, don't guess: quarantining ingested football records until every reference is reviewed

## Context

The previous step staged normalised match records from a fictional CSV feed and published
nothing. Before anything can be published, each staged record needs an answer to two
questions. What does it refer to: which canonical season, stage, round, clubs, venue and
match? And can the change it carries be published at all?

## The problem

A source says `ext-club-01` plays `ext-club-06` in round `r01` of `liga-ficticia-ingestao`
2033. Matching that by name ("it looks like the same club") is how football databases end up
with two copies of a club, or one club with another's history. The plan rules it out: no
fuzzy matching. A reference resolves only through an external mapping that a person
confirmed.

That makes quarantine the normal state at first. Until someone reviews the mappings, every
record waits, and the pipeline has to say exactly what is missing.

## Alternatives

- **Match by name with a similarity threshold.** Fast to start, impossible to audit.
  Rejected.
- **Fail the run on the first unresolved record.** One missing venue would stop a whole
  season. Rejected: a discrepancy blocks that record, not the run.
- **Attach a source record to an existing match with the same fixture.** Tempting, but
  that is a merge nobody reviewed. It becomes an explicit `map-match` command in the next
  task.

## Implementation

The rules are a pure module with no database access. For each page of the latest staged
records in a scope, the service prefetches everything the page needs (mappings, stages,
rounds, participations, current match snapshots) and asks `evaluate` for a verdict:

| Verdict | Meaning |
|---|---|
| `new` | everything resolves; no match yet, and the planned slot and fixture are free |
| `changed` | the mapped match's state differs and the match rules accept the change |
| `unchanged` | same state checksum as the published match |
| `conflict` | a rule or identity check fails, e.g. a published result changed at the source |
| `unresolved` | a reference is missing or only proposed |
| `held` | an open duplicate issue blocks the record until a reviewer resolves it |

Seasons, stages and rounds get scoped mapping keys, because `r01` exists in every season:
`liga-ficticia-ingestao/2033/pontos-corridos/r01`, with `/` and `%` escaped inside a part.
A new match gets a deterministic planned slot, `ing-` plus 24 hex digits of a hash of the
source and external id, so publishing it twice cannot create two matches.

Verdicts live in their own table, one row per staged record, with CHECKs that tie each
outcome to its columns: a `new` verdict must have a planned slot, a `changed` one must have
the match id and the version it expects. Records move between two new states,
`quarantined` and `reconciled`; a guard trigger keeps `blocked` final.

Issues explain the quarantine with identifiers only (mapping keys, field names, rule
names), never source values:

```json
{"refs": [{"entity": "club", "field": "home_ref", "key": "ext-club-01", "mapping": "proposed"}]}
```

Reconciliation closes its own issues when they stop applying. Once a reviewer confirms the
mappings, the next run resolves all 30 issues of the fictional season and plans 30 new
matches. An issue a reviewer marked as ignored stays quiet. The sync and the
reconciliation of a scope share one advisory lock, so they never interleave.

## Tests

The fictional season drives the acceptance criteria end to end. Without mappings, 30
records are quarantined with 30 issues, and the unmapped-keys report lists 1 season, 1
stage, 10 rounds, 6 clubs and 6 venues. A second run writes nothing. Confirmed mappings
turn the records into 30 `new` verdicts and close the issues. A proposed-only club keeps
its 10 matches in quarantine. A conflicts file changes an awarded 3-0 into a played 1-1,
and one published score into another. Both become `STATUS_CONFLICT` and the run still
succeeds.

A generated 24-club season (552 records) reconciles in 1 to 1.5 seconds locally, and in
0.35 seconds when nothing changed. The migration's round trip runs with reconciled and
quarantined records present.

## Trade-offs

- An unlinked duplicate holds every record with that external id until someone resolves
  it. That is safe, but it needs a person.
- One issue per quarantined record means a large backfill opens many issues. The report
  groups them by code and missing key, which is how they get fixed anyway.
- A record with a missing reference does not get its catalog checks until the reference
  resolves. That keeps each issue actionable.

## Next steps

The next task adds the operator side: `ingest sync`, `report`, `reconcile` and `resolve`
in the admin CLI, and `map-*` commands to propose and confirm mappings. After that comes
publication of the reconciled records as a dataset release.
