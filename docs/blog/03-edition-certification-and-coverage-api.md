---
title: "Signing off a season: certification that lapses, and a public coverage API"
slug: edition-certification-and-coverage-api
date: 2026-12-24
tags: [python, postgresql, fastapi, data-quality, football]
summary: "How Futverso lets a person certify that a season's data is complete, pinned to the exact report they read, makes that certification lapse on its own when the data changes, and publishes the coverage of every season without leaking private fields. Fictional data only."
status: draft
---

# Signing off a season: certification that lapses, and a public coverage API

## Context

The previous step taught Futverso to compute a coverage report for each season: how many
matches the rules call for, how many are stored, which checks fail and whether the season
is *ready* to be called complete. Ready is not the same as complete. A report that finds
nothing wrong only shows the data matches its rules. Someone still has to look at it and
sign it off.

This step adds that sign-off and makes the report public:

```bash
python -m futverso.cli.admin coverage certify --season liga-ficticia-demo/2031 \
  --expect-report 811c9053…69dd --note "Checked by hand" --actor cli:ops
```

```json
{"recorded": true, "status": "complete", "data_version": 6,
 "certification": {"state": "certified", "data_version": 6, "actor": "cli:ops", "...": "..."}}
```

and `GET /api/v1/seasons/{id}/coverage` returns the same season as `complete`.

## The problem

A certification is a claim about data at one point in time. Three things can go wrong
with it:

1. **The reviewer certifies something they did not see.** They read the report, a release
   lands while they decide, and they certify data they never looked at.
2. **The certification goes stale.** A match is corrected after the sign-off. The season
   still says `complete`, but nobody checked the new data.
3. **The public view leaks.** The internal report shows who certified a season, their note,
   the ingestion scopes and sources whose licence does not allow display.

## Alternatives

- **A `certified` flag on the season.** Simple, but someone has to remember to clear it.
  Every write path that touches a season's matches would have to clear it too, and a flag
  keeps no record of who certified what.
- **Certify without a checksum.** Fewer arguments, but it brings back problem 1.
- **Store the whole report at certification.** Exact, but the report can always be
  computed again from the immutable revisions. What we need to keep is the evidence:
  the data version, the checksum and a per-source snapshot.

We chose append-only rows that record the data version and checksum. The current state is
derived from the latest row.

## Implementation

Two append-only tables. `season_certification` holds `certify` and `revoke` rows in order
(an identity `seq`). `source_coverage` stores, for each `certify` row, what each source
contributed. Guard triggers refuse every update and delete (SQLSTATE 23000). They also
refuse a snapshot attached to a `revoke` row.

The state is a small pure function of the latest row, the current data version and
readiness:

```python
def certification_state(latest_action, certified_version, data_version, *, ready):
    if latest_action is None:
        return CertificationState.NONE
    if latest_action == "revoke":
        return CertificationState.REVOKED
    if certified_version == data_version and ready:
        return CertificationState.CERTIFIED
    return CertificationState.LAPSED
```

Nothing ever rewrites a certification. When a new release touches the season, its data
version moves past the certified one, and the next read says `lapsed`. When a source's
licence is withdrawn, the season stops being ready, and the certification lapses too.

Certifying takes two transaction-level advisory locks: the season's own lock, then the
publication lock that every release takes. Under both locks the command recomputes the
report and compares its checksum with the one the reviewer pinned. A mismatch is
`REPORT_STALE`, so problem 1 cannot happen. A season with any reason other than
`NOT_CERTIFIED` is `COVERAGE_NOT_CERTIFIABLE`, and the reasons are listed. Certifying a
season that is already certified records nothing.

One detail matters here: the checksum covers the *computed* report only, never the
certification. Otherwise certifying would change the checksum, and the second, idempotent
run would come back `REPORT_STALE`.

The public endpoint builds a separate response model from the same report. It reads the
report and `meta.dataset_version` in one `REPEATABLE READ` snapshot. It keeps only
sources approved for display, each tagged `approved` or `restricted`. It drops the
checksum, the ingestion scopes and the actor and note of a certification.
`GET /api/v1/sources` lists the display-approved sources with keyset pagination.

## Tests

- Pure tests of the five state transitions.
- Service tests:
  - a stale checksum is refused;
  - certification records the per-source snapshot (380/380 for the fictional 2031 season);
  - a second run is a no-op;
  - two concurrent certifications record exactly one row;
  - a withdrawn licence lapses the certification;
  - revoking twice is refused;
  - each forbidden update, delete and snapshot is refused with SQLSTATE 23000.
- CLI tests: argument validation, a dry run that keeps nothing, and a points deduction
  that lapses the certification, followed by revoking and certifying again.
- API tests:
  - the public shape, with no private keys anywhere in the body;
  - a hidden source;
  - the 404 for an unknown season;
  - keyset pages of `/sources`.
- A migration round trip with certification rows present, and the compose smoke test:
  - certify 2031 through the CLI, then read `complete` through the web proxy;
  - certify again (no-op);
  - certifying 2033 (10 of 380 fixtures) is refused.

## Trade-offs

- Licence reviews and ingestion changes are not serialized with certification. They lapse
  the certification on the next read instead of blocking it.
- Certification holds the global publication lock for a few milliseconds. A release that
  starts at that moment waits.
- The checksum is required. Scripts have to read the report first, and that is the point.

## Next steps

Scheduled ingestion (03.6): a Celery task that syncs the fictional provider on a schedule
with finite retries. After the licence gate, real editions can be ingested and certified
the same way.
