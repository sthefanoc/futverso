---
title: "Reading the licence before the first real match: Futverso's G1 gate"
slug: licence-gate
date: 2026-12-25
tags: [data-licensing, open-data, provenance, football, data-pipelines]
summary: "How Futverso chose its first real football data source: three free candidates read against their primary licence texts, a CC0 dataset mapped onto the database licence gate field by field, a takedown procedure that never deletes history, and the work that must land before a single real record is stored. A proposal pending the owner's approval; not legal advice."
status: draft
---

# Reading the licence before the first real match: Futverso's G1 gate

## Context

By the end of task 03.7, Futverso had a complete ingestion pipeline. It could fetch
records, stage them, reconcile them, publish them, check coverage, certify editions,
schedule jobs and backfill several seasons over HTTP. Every byte it had processed was
fictional. That was on purpose. Since Stage 02, a licence gate in PostgreSQL has refused
to publish a record whose source is not approved for storage and display
([the provenance post](02-source-provenance-and-licence-gate.md)). Ingestion has also
refused any source that is not synthetic.

Gate G1 is where that changes. The owner chose **option B**: only free sources with an
explicit licence, and **no paid API (budget 0)**. This post explains how the candidates
were read and what [ADR-029](../adr/ADR-029-g1-licence-gate-and-first-sources.md)
proposes.

> This is an engineering reading of published terms, not legal advice. A commercial launch
> needs counsel.

## Read the primary text, not the reputation

Every claim in the ADR comes from a file that was fetched on the day of the review:

```bash
curl -s https://raw.githubusercontent.com/openfootball/football.json/master/LICENSE.md | head -1
# CC0 1.0 Universal
git ls-remote https://github.com/openfootball/football.json HEAD
# d2e7f3a19cc33c927bc094a6206e6251475cfa20  HEAD
```

The licence was also read at that commit, so the review names the exact text it approved.
Where something could not be checked, such as the upstream history or where contributors
take the results from, the ADR says **unverified** rather than guessing.

## Three candidates, three different answers

| | openfootball | Wikidata | StatsBomb Open Data |
|---|---|---|---|
| Licence | CC0 1.0 | CC0 (structured data) | Proprietary user agreement |
| Commercial use | Yes | Yes | No |
| Redistribution | Yes | Yes | No |
| Results | Yes | Thin | Selected tournaments |
| Verdict | **First source** | Later, for metadata | Rejected |

**StatsBomb** is the instructive case. The data is excellent and free to download, but
the user agreement is not an open licence. It forbids providing the data "to any external
or third party" and forbids commercial exploitation. A public website that shows the data
is distribution. Free to download is not the same as free to publish.

**Wikidata** is CC0 and well documented, with clear query limits: a 60-second deadline, 5
parallel queries per IP and a required `User-Agent`. But it describes clubs and
competitions, not matches. One SPARQL count found 69 season items for the Brazilian Série
A and no match items attached to them. It is a good cross-reference source for later.

**openfootball's `football.json`** has the simplest terms possible:

> The football.json schema, data and scripts are dedicated to the public domain. Use as
> you please with no restrictions whatsoever.

It also covers exactly what 03.8 needs: fixtures and results per competition-season, as
static JSON.

## CC0 does not mean "no risk"

Two clauses of CC0 matter more than the headline:

- §4(a): "No trademark or patent rights held by Affirmer are waived".
- §4(c): "Affirmer disclaims responsibility for clearing rights of other persons".

So Futverso uses club and competition names only as identifiers, never crests or logos.
It also records in the source row that the upstream origin of the data is not documented.
And it keeps personal data out. The league files that were checked carry no player names,
but other openfootball files carry scorers (`goals1`/`goals2`). The adapter will drop
those fields before anything is stored.

## Mapping a licence onto the gate

The gate is a row, so the decision is a row too:

```text
slug                  openfootball-football-json
kind                  dataset
licence_status        approved
allows_*              true (all six; CC0 grants every use)
attribution           Match data: openfootball football.json, public domain (CC0 1.0)
raw_retention_days    365
reference_uri         https://raw.githubusercontent.com/openfootball/football.json/<commit>/2025/br.1.json
```

Pinning each fetch to a commit gives every observation a reference that cannot change.
That URL already passes the `reference_uri` CHECK: https, with no query and no
credentials.

The data also has quirks for 03.8 to handle:

- `score` is sometimes `[0, 0]` and sometimes `{"ft": [...], "ht": [...]}`;
- times have no time zone;
- teams are free-text names.

## Taking data down without deleting history

Revisions in Futverso are immutable (ADR-008), so a takedown cannot be a `DELETE`. The
procedure is:

1. revoke the source (`review_source_terms`), which stops new publications at once;
2. stop the scheduled scopes;
3. purge the raw payloads with ADR-018's `purge_payloads`;
4. purge the staged payloads;
5. hide the affected revisions from public reads;
6. verify the result and log it.

Steps 4 and 5 do not exist yet. `staging_record.normalized_payload` is a second copy of
licensed data that the existing purge never touched, and nothing yet withholds a published
result. The ADR therefore makes three items **prerequisites of 03.8**: the staged purge,
the suppression of public reads, and admin commands to register, review and purge sources.

## Without rights

Until the owner approves, nothing changes. Futverso stays synthetic: no real source in
`GET /sources`, none in `source_refs`, and no certified real edition. Real data reaches
production only after the prerequisites have merged and an edition is certified.

## What is next

The ADR ends with eleven numbered owner decisions, each with a recommended default. They
include the first editions (Série A 2025, then 2026 or two complete Premier League
seasons), the access method and what a takedown hides. Once they are approved, 03.8 builds
the prerequisites and then the first real adapter.
