# ADR-025: Source references on the match resource

- Status: Accepted; the decisions marked below were approved by the owner on 2026-12-24
- Date: 2026-12-24

## Amended by 03.8a

[ADR-030](ADR-030-takedown-staged-purge-and-source-cli.md): `source_refs` omits the references of a source that withholds the match's season,
and a match whose current revision it backs reads `result_state: withdrawn` with no status
or result.

## Context

The 02-domain "API/CLI" section lists `source_refs` on the match resource, and Stage 03 asks
every visible match for a reference and a version. The field was deferred until a task
published ingested records (owner decision, 2026-12-23). 03.4a
([ADR-024](ADR-024-publication-of-ingested-records.md)) now writes revisions that name
their `source_record`. Two constraints shape what the API may say about them:

- The licence gate of [ADR-018](ADR-018-source-provenance-and-licence-gate.md): only a
  source whose licence is approved and whose display use is allowed may be shown, and a
  source can lose either at any time.
- The match list contract of [ADR-016](ADR-016-list-pagination-contract.md): keyset pages read in
  one `REPEATABLE READ` snapshot, with a bounded number of statements per page.

## Decision

- **Refs come from published revisions.** *(Approved by the owner, 2026-12-24.)* A match's
  refs are the `source_record` rows linked by its revisions up to the displayed revision's
  version (`match_revision.version <= revision.version`), never by the mappings or the
  staging tables. A manual or seeded revision has no record and adds no ref.
- **Only `record_type = 'match'` records** of a source with `licence_status = 'approved'`
  and `allows_display = true`. A source that loses either disappears from `source_refs`
  at the next read; the match and its revision stay.
- **Shape.** `source_refs: [{source, external_id, reference_uri, attribution, version}]`,
  required (an empty list when nothing qualifies). `source` is the source slug; `version`
  is the latest revision version (≤ the displayed one) that cites that
  `(source, external_id)`; `reference_uri` and `attribution` come from that latest record
  and source. One entry per `(source, external_id)`, sorted by source then external id.
  *(Exposing `external_id` and `reference_uri` for display-approved sources: approved by
  the owner, 2026-12-24.)*
- **Never exposed:** payloads, checksums, `source_record` ids, licence notes, terms URLs and
  the other licence fields.
- **Two batched statements per page.** One `VALUES` bound list of `(match_id,
  max_version)` joined to `match_revision`, grouped by `(match_id, source_record_id)` in
  the matches module; one `provenance.public.displayable_match_records` lookup of the
  distinct record ids. Both run in the page's snapshot, so the statement count does not
  grow with the page size. The matches module reads provenance only through its public
  module (an AST boundary test allows `queries.py`).
- **Demo season 2033 and packaged feed.** *(Approved by the owner, 2026-12-24.)* The seed
  adds a structure-only 2033 edition (20 clubs, 38 rounds, the 2031 ruleset, status
  `scheduled`, no fixtures and no extra release). The packaged
  `futverso-demo-feed-2033.csv` (10 fictional round-1 fixtures of `futverso-demo`) is
  synced, mapped (season, stage and round), reconciled and approved through the CLI, which
  publishes release 13 with ten refs. Compose smoke runs that flow end to end.

## Consequences

- The OpenAPI document and the TypeScript client gain a required `source_refs` field on
  `Match`; the generated client is regenerated, never edited.
- Revoking display or the licence hides a source on the next read without a new release;
  `meta.dataset_version` does not change, so a cache keyed on it alone may show refs a
  little longer. Takedown of payloads (ADR-018) does not touch refs, which never carry one.
- A source with several records for one match shows one entry per external id; history of
  older `reference_uri` values stays in the database, not in the API.
- The list and the detail share the query, so both show the same refs for a revision.

## Alternatives considered

- **Refs from `external_mapping`.** Rejected: a mapping says how a source names a match,
  not which source contributed the published values, and it exists before publication.
- **Embedding refs in `match_revision`.** Rejected: a licence change would need new
  revisions to hide a source.
- **A per-match lookup.** Rejected: N+1 statements per page.
