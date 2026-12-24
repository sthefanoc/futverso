---
title: "Awarded results are corrections, in both directions"
slug: awarded-results-are-corrections
date: 2026-12-24
tags: [python, domain-modeling, state-machines, football]
summary: "Why Futverso now refuses to turn an awarded result back into a played one unless the release is an explicit correction, and why that matters before automated ingestion starts publishing."
status: draft
---

# Awarded results are corrections, in both directions

## Context

Every change to a match in Futverso is a new immutable revision inside a numbered dataset
release ([ADR-008](../adr/ADR-008-immutable-match-revisions-and-dataset-releases.md)). A small
transition table decides which status a match may move to next. A release whose cause is
`correction` may leave that table, because a correction says "the earlier data was wrong",
not "something happened on the pitch".

An awarded result (a walkover or a tribunal decision) is not something that happens on the
pitch either. In task 02.4a we made `finished → awarded` correction-only. The reverse
direction, `awarded → finished`, was still allowed as an ordinary update.

## Problem

Stage 03 is about to give an automated publisher, ingestion, the right to write releases.
With the old table, a source that re-sent a played score for a match a tribunal had
already awarded would silently overturn the award in a routine `ingestion` release. The
history would still be there, but the release would claim the change was a normal update.

## Alternatives

- **Leave it open and rely on reconciliation (03.3) to catch it.** That puts a domain rule
  in one caller instead of the write service that all callers share.
- **Forbid the move entirely.** Real decisions do get overturned on appeal, so the data
  must be able to follow.
- **Make it correction-only.** The move stays possible, but only a release that says it is
  a correction can make it. This is what the owner chose on 2026-12-23.

## Implementation

The change is one line in `apps/api/src/futverso/modules/matches/rules.py`:

```python
    # Moving between a played result and an award, in either direction, is a correction
    # (owner decisions, 2026-12-23).
    S.FINISHED: frozenset({S.FINISHED}),
    S.AWARDED: frozenset({S.AWARDED}),
```

`check_transition` already skips the table for corrections, so no other code changes. An
award may still be updated with another award (for example, a new note), because each
status includes itself.

## Tests

- The unit transition matrix in `tests/unit/matches/test_rules.py` now expects
  `awarded → awarded` only.
- `tests/integration/provenance/test_publish_gate.py::test_a_played_result_over_an_award_is_a_correction`
  creates an awarded match with fictional data and checks that:
  - a `manual` release and an `ingestion` release (citing a synthetic source record) are
    both refused with `InvalidStatusTransitionError`, and nothing is written;
  - an award-to-award update still publishes;
  - a `correction` release turns the award into a played 2–2 result.
- Locally on PostgreSQL 16: 385 unit and 217 integration tests passed; CI runs the
  integration suite on PostgreSQL 17.

## Trade-offs

An operator who wants to record an overturned award must now say "correction" explicitly.
That is the point: the release cause is part of the audit trail, and consumers such as
standings (Stage 04) can treat corrections differently from routine updates.

## Next steps

Task 03.3 reconciles staged ingestion records against the catalog through confirmed
external mappings. With this rule in the write service, it cannot overturn an award by
accident, whatever the source sends.
