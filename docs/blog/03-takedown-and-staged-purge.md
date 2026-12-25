---
title: "Taking data down without rewriting history: Futverso's takedown and staged purge"
slug: takedown-and-staged-purge
date: 2026-12-25
tags: [data-licensing, provenance, postgresql, api-design, football]
summary: "How Futverso withholds a source's results from every public read without deleting a single revision: a one-way purge guarded by a trigger, an append-only takedown table where the latest row wins, and an API that says 'withdrawn' instead of lying with a stale score."
status: draft
---

# Taking data down without rewriting history

## Why revisions are never deleted

Every published match in Futverso is an immutable revision inside a dataset release
(ADR-008). Standings, coverage reports and certifications point at those versions. If a
source asks us to stop using its data, deleting its revisions would change what release 12
*was*, silently. So task 03.8a separates two things:

- **the payload** (the licensed copy of the data) can be purged, and is;
- **the published facts** stay in history but are **withheld** from every public read.

## A purge the database can check

Staged records keep a normalised copy of the source's row. The purge sets it to NULL once
and records when. The guard trigger allows exactly that change and nothing else in the same
statement:

```sql
OR ((NEW.normalized_payload, NEW.normalized_payload_purged_at)
        IS DISTINCT FROM (OLD.normalized_payload, OLD.normalized_payload_purged_at)
    AND NOT (OLD.normalized_payload IS NOT NULL AND NEW.normalized_payload IS NULL
             AND OLD.normalized_payload_purged_at IS NULL
             AND NEW.normalized_payload_purged_at IS NOT NULL
             AND (NEW.validation_state, NEW.published_version)
                 IS NOT DISTINCT FROM (OLD.validation_state, OLD.published_version)))
```

The checksum is part of the frozen identity, so a later sync of the same data is still
recognised. Reconciliation and approval skip purged records; a re-sync stages them again.

## Takedowns as rows, not flags

`source_takedown` is append-only. Each row is a `withhold` or a `reinstate` of a whole
source or of one season. The latest row in effect wins, picked with `DISTINCT ON`:

```sql
SELECT DISTINCT ON (source_id, season_id) source_id, season_id, action
FROM source_takedown
WHERE effective_at <= now()
ORDER BY source_id, season_id, effective_at DESC, seq DESC
```

A takedown can be scheduled (`--effective-at`), lifted, and audited, and the request's
summary is the only text kept: never the requester's identity.

## What the API says

A withheld match keeps its fixture but loses its result:

```json
{
  "id": "6f1c…",
  "home": {"club_id": "…"}, "away": {"club_id": "…"},
  "result_state": "withdrawn",
  "status": null,
  "kickoff": {"precision": "exact", "local_date": "2033-03-12", "at": "2033-03-12T19:00:00Z"},
  "score": null, "extra_time": null, "penalties": null,
  "counted": false,
  "source_refs": []
}
```

Suppressing fields is not enough: `GET /matches?status=finished` would still reveal that the
match finished. So a status filter adds a `NOT EXISTS` on the withhold, and withdrawn
matches never match it. Coverage reports `RESULTS_WITHHELD`, which is blocking, so a
certified season lapses on its own.

## The procedure is four commands

```bash
python -m futverso.cli.admin source review --source S --status rejected \
  --note "Takedown request" --reviewed-on 2026-12-25 --actor owner:me
python -m futverso.cli.admin source purge --source S --before 2026-12-25T12:00:00+00:00 \
  --raw --staged --actor owner:me
python -m futverso.cli.admin source takedown --source S --reason "Rights holder request" \
  --actor owner:me
python -m futverso.cli.admin source show --source S
```

The integration test runs exactly this on the fictional demo source and then checks that
no payload remains, `GET /sources` omits it and every match reads `withdrawn`. With it in
place, the first real source (openfootball, CC0) can be ingested in 03.8b.
