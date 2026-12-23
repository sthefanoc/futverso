# ADR-016: List pagination contract (keyset cursors)

- Status: Accepted
- Date: 2026-12-23

## Context

The catalog read API (task 02.1b) is the first API with list endpoints, and every later
stage adds more (stages, rounds, matches, standings, history). [00-architecture.md
§5](../00-architecture.md) asks for stable pagination, enumerated filters and no SQL
column chosen by the user. Lists grow as data is ingested, so the contract has to stay
correct while rows are inserted between two page requests, and it has to be the same
everywhere so the web app and the TypeScript client handle every list one way.

## Decision

- **Envelope.** Every list response is `{"items": [...], "next_cursor": string | null,
  "meta": {"limit": int}}`, with a concrete schema per resource (`CompetitionList`,
  `SeasonList`, `ClubList`) so OpenAPI names stay stable. `next_cursor` is `null` on the
  last page. There is no total count: counting a filtered table on every request is
  expensive and the UI does not need it yet.
- **Page size.** `limit` defaults to 25 and accepts 1 to 100; anything else is a 422.
- **Fixed sorts.** Each endpoint has one documented order that ends with `id`, so it is
  total and stable (`slug, id` ascending for competitions and clubs; `label, id`
  descending for the seasons of a competition). There is no `sort` parameter.
- **Keyset, not offset.** The next page is read with a row comparison on the sort keys of
  the last returned row (`(slug, id) > (:slug, :id)`; `<` for a descending sort), using
  the same expressions as `ORDER BY`, so paging follows the database collation. Inserts
  between requests never duplicate or skip rows that existed before, and deep pages cost
  the same as the first. The service reads `limit + 1` rows to know whether a next page
  exists.
- **Cursor format.** base64url without padding of compact JSON `{"v": 1, "s": <scope>,
  "f": <fingerprint>, "k": [<sort keys>]}`, at most 512 characters. `s` names the endpoint
  and its sort (for example `clubs:slug-asc`); `f` is the first 16 hex digits of the
  SHA-256 of the canonical JSON of the request's filters (including the parent resource,
  for example the competition id). `limit` is not part of the binding: a client may change
  the page size between pages.
- **Validation.** A cursor that is empty, too long, not base64url or JSON, from another
  version or endpoint, issued for other filters, or with keys of the wrong number or type
  is rejected with **400 `INVALID_CURSOR`** (Problem Details, fixed detail). Malformed
  ordinary parameters stay 422, because they fail the declared schema; a cursor is valid
  as a string and only fails its semantic checks, which is a 400.
- **Unsigned cursors.** A cursor holds no secret and its keys only become bound SQL
  parameters; tampering can only move the page position within data the caller can
  already list. Signing would add a key to manage for no protection. Raw tokens are never
  logged (the access log omits query strings).
- **Strict query parameters.** Query models use `extra="forbid"`: an unknown parameter is
  a 422 naming it, never silently ignored (a typo would otherwise return unfiltered data).

## Consequences

- New list endpoints reuse `futverso.core.pagination` (`encode_cursor`, `decode_cursor`,
  `Limit`, `Cursor`, `ListMeta`) and declare their 400 response with
  `problem_responses(400)`.
- Clients cannot jump to page N or show "page 3 of 12". If a screen needs totals, add an
  explicit, separately cached count.
- Changing an endpoint's sort or filters invalidates its outstanding cursors (they fail
  with 400 and the client restarts from the first page), which is acceptable for
  short-lived tokens.
- A cursor format change bumps `v`.

## References

- [00-architecture.md §5](../00-architecture.md)
- [02-domain.md](../02-domain.md)
- `apps/api/src/futverso/core/pagination.py`, `apps/api/src/futverso/modules/catalog/queries.py`
