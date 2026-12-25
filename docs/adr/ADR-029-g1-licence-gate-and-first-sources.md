# ADR-029: G1 licence gate and the first real sources

- Status: **Accepted**. The owner approved decisions D1–D11 below, with their defaults, on
  2026-12-25. Nothing real is ingested until the 03.8 prerequisites are merged.
- Date: 2026-12-25
- Scope: gate G1. It chooses the first real source for 03.8 and lists the work 03.8 needs
  first. It changes no code and amends no ADR.

> **This is not legal advice.** It is an engineering reading of the published terms, made
> to configure the licence gate of [ADR-018](ADR-018-source-provenance-and-licence-gate.md).
> Before a commercial launch, the owner should have counsel review the sources, the
> trademarks and the personal-data basis (LGPD and GDPR).

## Context

The owner chose **option B** for G1: only free sources with an explicit licence and **no
paid API (budget 0)**. Three candidates were reviewed in this order: openfootball, Wikidata
and StatsBomb Open Data. The standing G1 rules ("Owner decisions in Stage 03", item 3, in
[development-progress.md](../development-progress.md)) are: free datasets with an explicit
licence first; no paid API without an approved budget; a takedown purges raw and staged
payloads and hides the affected revisions from public reads, never deleting a revision;
without rights the product stays private or synthetic.

The gate already exists in code: a `source` row carries the licence status and six uses
(`allows_storage`, `allows_display`, `allows_redistribution`, `allows_derived`,
`allows_ml`, `allows_fantasy`), `attribution`, `raw_retention_days`, `terms_url`, the review
date and reviewer and a `licence_note` (≤500 characters). `publish_release` refuses a record
whose source is not approved for storage and display (ADR-018). Ingestion is limited to
synthetic sources (ADR-022), and HTTP to `.example` hosts (ADR-028 D3).

## Method

Primary sources were fetched on 2026-12-25. Raw GitHub files were read with `curl`, and
web pages with a fetch tool. Data files were inspected in memory only. Nothing was saved
to the repository. Points that could not be checked are marked **unverified**.

| Candidate | Fetched |
|---|---|
| openfootball | `raw.githubusercontent.com/openfootball/football.json/master/LICENSE.md` and `README.md`; the same `LICENSE.md` at commit `d2e7f3a19cc3` (`git ls-remote` HEAD); `openfootball/brazil` (`README.md`, `LICENSE.md`; GitHub shows the repo as `openfootball/south-america`); the GitHub pages of both repos (licence shown: CC0-1.0); `2025/br.1.json`, `2026/br.1.json`, `2024-25/en.1.json`, `2025-26/en.1.json`, `2026-27/en.1.json`, `2025-26/de.1.json`, `worldcup.json/2022/worldcup.json` |
| Wikidata | `wikidata.org/wiki/Wikidata:Licensing`, `Wikidata:Data_access`, `mediawiki.org/wiki/Wikidata_Query_Service/User_Manual`, `foundation.wikimedia.org/wiki/Policy:User-Agent_policy`; one SPARQL count query |
| StatsBomb | `raw.githubusercontent.com/statsbomb/open-data/master/README.md` and `LICENSE.pdf` ("StatsBomb Public Data User Agreement", last updated 8 September 2023); `data/competitions.json` |
| GitHub | `docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies` |

The GitHub REST API could not be used for these third-party repos from this session, so
commit dates and the history of the upstream repos are **unverified**.

## Findings

### 1. openfootball (`football.json`, country repos)

- **Licence:** CC0 1.0 Universal, in `LICENSE.md` of `football.json` and of
  `brazil`/`south-america` (the two files are identical). The README says: "The
  football.json schema, data and scripts are dedicated to the public domain. Use as you
  please with no restrictions whatsoever." CC0 §2 waives all rights "for any purpose
  whatsoever, including without limitation commercial, advertising or promotional
  purposes". The rights waived include "database rights (such as those arising under
  Directive 96/9/EC…)".
- **Commercial use, redistribution, storage and display:** all allowed.
- **Attribution:** not required.
- **Share-alike:** none.
- **Restrictions:** CC0 §4(a): "No trademark or patent rights held by Affirmer are
  waived". CC0 §4(c): "Affirmer disclaims responsibility for clearing rights of other
  persons that may apply to the Work". The waiver covers only the rights that the
  contributors themselves hold.
- **Coverage:** match fixtures and results. A file is one competition-season, for example
  `2025/br.1.json` (Brasileiro Série A 2025) or `2024-25/en.1.json`. Each match has
  `round`, `date`, `time`, `team1`, `team2` and `score` (`ft`, sometimes `ht`). There are
  no ids, no venues, no lineups and no events in the league files checked.
  `worldcup.json` adds `goals1`/`goals2` with scorer names, and `ground`.
- **Format and access:** static JSON over `raw.githubusercontent.com`. The README calls this
  "Public JSON API Service - No API Key Required". The files are generated from the
  Football.TXT files in the country repos. No rate limit is documented. GitHub's Acceptable
  Use Policies define scraping as "extracting information from our Service via an
  automated process, such as a bot or webcrawler". They also allow GitHub to throttle
  excessive use. A few requests a day, each pinned to a commit, stay far from either.
- **Freshness:** the README says the latest season files are "auto-updated once a day (5
  o'clock UTC)" from Football.TXT, "for now there's no automatic (daily) update" upstream.
  Observed at commit `d2e7f3a`:

  | File | Matches | With a full-time score |
  |---|---|---|
  | `2025/br.1.json` | 380 | 380 |
  | `2026/br.1.json` | 380 | 277 (81 without a time) |
  | `2024-25/en.1.json` | 380 | 380 |
  | `2025-26/en.1.json` | 380 | 380 |
  | `2026-27/en.1.json` | 380 | 50 |

  `2024/br.1.json` and `2023/br.1.json` returned 404 on `master` on 2026-12-25. Whether
  older Brazilian seasons exist in the Football.TXT repo is **unverified**.
- **Quality notes for 03.8:**
  - `score` is either a list (`[0, 0]`) or an object (`{"ft": [...], "ht": [...]}`).
  - `time` is a local time with no time zone.
  - Teams are free-text names, so the external id must be derived, and a renamed team
    changes it.
- **Risks:**
  - *Upstream provenance:* the README does not say where contributors take the results
    from (**unverified**). Under CC0 §4(c) any third-party rights are ours to assess.
    Final scores and dates are facts. The residual risk is a database right of whoever
    compiled the original data.
  - *Trademarks:* club and competition names (for example "Brasileiro Série A") are marks
    of their owners. Use the names only as identifiers. Use no crests, logos or kits.
  - *Personal data:* the league files checked hold no player names. Files with
    `goals1`/`goals2` do: player names are personal data under the LGPD and GDPR, and
    processing them needs a lawful basis. That question is for counsel and is out of
    scope here.

**Verdict:** acceptable as the first source, within the limits of D3 and D4 below.

### 2. Wikidata

- **Licence:** Wikidata:Licensing says "All structured data (i.e. the main, Property,
  Lexeme, and EntitySchema namespaces) is released into the public domain". It also says
  "All data in Wikidata has a CC0 license." Text in other namespaces is CC BY-SA 4.0.
- **Commercial use, redistribution, storage and display:** allowed for structured data.
- **Attribution:** none stated (the page has no attribution clause).
- **Share-alike:** only for text in other namespaces, which we do not use.
- **Restrictions:** images such as club logos (`P154`) are Commons files under their own
  licences and are usually trademarks. They are outside the CC0 grant, so do not use them.
- **Coverage:** club and competition metadata: names, founding dates, stadiums,
  coordinates and cross-identifiers. Match coverage is thin. A SPARQL count on 2026-12-25
  found 69 season items for "Campeonato Brasileiro Série A" (`Q206813`) and 0 items typed
  association football match (`Q16466010`) attached to those seasons.
- **Format and access:** SPARQL (`query.wikidata.org`), the Action API, or dumps ("Use a
  dump when your result set is likely to be very large"). WDQS limits: a "hard query
  deadline … set to 60 seconds"; "60 seconds of processing time each 60 seconds" per user
  agent and IP; "30 error queries per minute"; "5 parallel queries per IP". 429 responses
  carry `Retry-After`. Wikimedia "require a HTTP User-Agent header for all requests"
  with contact information.
- **Freshness:** live, edited by the crowd; quality varies by item.
- **Risks:** crowd edits (vandalism, stale values); logos and trademarks; personal data on
  player items (not needed).

**Verdict:** suitable later as a metadata and cross-reference source. It is not a results
source. Its review is deferred (D7).

### 3. StatsBomb Open Data (`statsbomb/open-data`)

- **Licence:** the "StatsBomb Public Data User Agreement", a contract, not an open
  licence. §1.2.1: the user may not "edit, distort, distribute, reproduce, sell or in any
  way provide the data to any external or third party". §1.2.2: the user may not
  "commercially exploit the data or any analysis derived from the use of the Service".
  §1.4 requires crediting "any publication of analysis … with the StatsBomb brand logo".
  §2.1 lets StatsBomb "withhold the Service at any time without prior warning". §7: "all
  data provided through the Service, is the property of StatsBomb". English law governs.
  The README asks users to "state the data source as StatsBomb and use our logo".
- **Commercial use:** no. **Redistribution:** no.
- **Storage and display:** private research only; no public display of the data.
- **Attribution:** the StatsBomb logo on any published analysis.
- **Share-alike:** none, but contract terms apply (§1.2).
- **Coverage:** 80 competition-seasons, for example World Cup 1958–2022, Euro 2020/2024
  and La Liga 1973–2021. Matches, lineups, events and 360 frames. Player names
  throughout. The newest `match_updated` is 2026-05-26. There is no Brasileirão.
- **Format and access:** JSON exported from the StatsBomb API on GitHub. Registration is
  requested (§2.2).
- **Risks:** a breach of contract if displayed in the product; personal data; mandatory
  logo.

**Verdict:** rejected for Futverso. A public product would distribute the data, and §1.2.1
forbids that. Do not register it (D8).

### Comparison

| | openfootball | Wikidata | StatsBomb |
|---|---|---|---|
| Licence | CC0 1.0 | CC0 (structured data) | Proprietary user agreement |
| Commercial use | Yes | Yes | No (§1.2.2) |
| Redistribution | Yes | Yes | No (§1.2.1) |
| Store and display | Yes | Yes | No public display |
| Attribution | Not required | Not required | Logo required (§1.4) |
| Share-alike | No | No (data) | n/a (contract) |
| Results and fixtures | Yes | Thin | Selected tournaments |
| Lineups and events | No (league files) | No | Yes |
| Personal data | None in league files | On player items | Yes |
| Access | Raw files, no key | SPARQL, API, dumps (rate limited) | Raw files |
| Cost | 0 | 0 | 0 |
| **Verdict** | **Approve (first source)** | Defer (metadata later) | Reject |

## Decision

### First source for 03.8: `openfootball/football.json`

The proposed `source` row, written by the 03.8 registration and review:

| Field | Value |
|---|---|
| `slug` | `openfootball-football-json` |
| `name` | `openfootball football.json` |
| `kind` | `dataset` |
| `homepage_url` | `https://github.com/openfootball/football.json` |
| `terms_url` | `https://github.com/openfootball/football.json/blob/master/LICENSE.md` |
| `licence_status` | `approved` |
| `allows_storage`, `allows_display`, `allows_redistribution`, `allows_derived`, `allows_ml`, `allows_fantasy` | all `true` (CC0 grants every use; these record what the licence allows, not what the product does yet) |
| `attribution` | `Match data: openfootball football.json, public domain (CC0 1.0)` (a courtesy, not required) |
| `raw_retention_days` | `365` (a pinned commit can be fetched again; not enforced yet, see debt) |
| `terms_reviewed_on` / `terms_reviewed_by` | the approval date / the approving owner's handle |
| `is_synthetic` | `false` |
| `licence_note` | `CC0 1.0 Universal (LICENSE.md; README: "dedicated to the public domain"), reviewed at commit d2e7f3a. CC0 4(a) and 4(c): no trademark waiver, third-party rights not cleared. Upstream sources of the Football.TXT data are not documented. Club and competition names are identifiers only, no crests. League match files only; player fields (goals1, goals2) are never stored.` (369 characters) |

Access: `https://raw.githubusercontent.com/openfootball/football.json/<commit>/<season>/<code>.json`
pinned to a commit SHA. The same URL is the record's `reference_uri`: it is https and has no
query or credential, so it passes the CHECK. 03.8 amends ADR-028 D3 to allow
`raw.githubusercontent.com` for this source only, and amends ADR-022 to lift the
synthetic-only guard for approved sources.

### Fields that may be stored and displayed

| Upstream field | Stored (raw and staged) | Displayed |
|---|---|---|
| Competition and season (file name, `name`) | Yes | Yes, through the canonical competition and season |
| `round` | Yes | Yes, as the canonical round |
| `date`, `time` | Yes | Yes, once a time zone rule is fixed in 03.8 |
| `team1`, `team2` | Yes | Through reviewed club mappings only (canonical names) |
| `score.ft` | Yes | Yes |
| `score.ht` | Yes | Yes, where present |
| `goals1`, `goals2`, any player name | **No**: the adapter drops them before storage | No |
| Crests, logos, kits | Never fetched | No |

### Prerequisites for 03.8 (must merge before the first real record is stored)

1. **Staged-payload purge.** This is the missing piece in the debt table.
   `staging_record.normalized_payload` is copied licensed data, and `purge_payloads`
   does not cover it. Add `normalized_payload_purged_at`. Extend the staging guard so the
   only new update sets the payload to NULL once and stamps the time, keeping the
   checksum. Add a service `purge_staged_payloads(source_id, staged_before)`. A purged
   record can no longer be reconciled or approved.
2. **Public takedown suppression.** Revisions are never deleted (ADR-008), so add an
   append-only record of a takedown: source, scope, actor, reason and effective time.
   Public reads of matches, and later standings, then withhold the result fields of
   revisions that cite that source (D6). `source_refs` and `GET /sources` already hide a
   source once display is revoked (ADR-025, ADR-026).
3. **Admin CLI for sources:** `source register`, `source review` and `source purge` (raw
   and staged). The services exist, but there is no command (ADR-021 style, with
   `--dry-run`, `--actor` and an audit line).

### Takedown procedure

1. **Intake.** Record the request: who asked, what it covers, and the date. Record it in
   the review `note` and in the takedown record (prerequisite 2).
2. **Revoke.** Run `review_source_terms`, with `rejected`, or `approved` with
   `allows_display = false` for a partial request. This takes the `FOR UPDATE` lock, so
   publications in flight finish first. Then:
   - new records, mappings and publications are refused (ADR-018);
   - `source_refs` and `GET /sources` hide the source on the next read;
   - coverage reports the source as not display-approved, and certifications lapse
     (ADR-026).
3. **Stop collection.** Remove the source's scopes from `INGEST_SYNC_SCOPES`.
   `ensure_ingestible` already refuses a source that is not approved.
4. **Purge raw payloads.** Run `purge_payloads(source_id, acquired_before=now)`. Payloads
   become NULL, `payload_purged_at` is stamped, and checksums stay.
5. **Purge staged payloads** with `purge_staged_payloads` (prerequisite 1). Without it,
   step 4 leaves a normalised copy in `staging_record`.
6. **Hide revisions.** Write the takedown record, then emit a `data.changed` event so that
   caches drop the affected reads. Revisions, releases and checksums stay as history.
7. **Verify and log.** Confirm the following:
   - no non-NULL payload of the source remains in `source_record` or `staging_record`;
   - the public match reads show no withheld result;
   - `GET /sources` omits the source.

   Record the outcome in `development-progress.md`.

### Without rights

- Until the owner approves this ADR, and for any source whose licence is not approved,
  the product stays as it is today: synthetic data only, with `is_synthetic` sources and
  `.example` URLs. No real source appears in `GET /sources` or in `source_refs`.
- Coverage shows a season with no display-approved source as not ready. No edition is
  certified without one.
- Real data reaches `production` only after the 03.8 prerequisites are merged and an
  edition is certified (03.9).

### Budget

No paid API. **Budget: 0.** A paid source needs a new owner decision with an approved
budget.

## Owner decisions (approved by the owner on 2026-12-25)

1. **D1 First source:** approve `openfootball/football.json` with the `source` row above.
   *Default: approve.*
2. **D2 Uses:** set all six uses to `true` as CC0 allows. The alternative is to grant ML
   and fantasy only when those stages begin. *Default: all six `true`.*
3. **D3 Scope:** use league match files only (`<season>/<code>.json`), with player fields
   dropped before storage. No `worldcup.json`, no Football.TXT parsing.
   *Default: approve.*
4. **D4 Editions:** in 03.8, Brasileiro Série A 2025 (complete, 380/380). In 03.9, Série
   A 2026 once it is complete, or else Premier League 2024/25 and 2025/26 (both 380/380).
   *Default: as stated.*
5. **D5 Access:** raw GitHub URLs pinned to a commit SHA. The operator bumps the pin to
   pick up new results. Allow at most one request per file per day. Send an informative
   `User-Agent`. *Default: approve; a scheduled daily sync waits for 03.8's
   match-day windows debt.*
6. **D6 What a takedown hides:** withhold the result fields (score, status) of the
   affected matches and show "data withdrawn". Fixtures from other sources stay. The
   standings that depend on those matches are marked unavailable.
   *Default: approve; prerequisites 1–3 merge before 03.8.*
7. **D7 Wikidata:** do not register it now. Review it later as a metadata and
   cross-identifier source, with no images or logos. *Default: defer.*
8. **D8 StatsBomb:** reject, and do not register it. *Default: reject.*
9. **D9 Attribution:** show the courtesy attribution above on source and coverage pages.
   *Default: yes.*
10. **D10 Retention:** `raw_retention_days = 365`. The pruning job is debt.
    *Default: approve.*
11. **D11 Counsel:** have a lawyer review the source provenance, trademarks and LGPD and
    GDPR before any commercial launch. This does not block 03.8 on `staging`.
    *Default: approve.*

## Consequences

- 03.8 starts with prerequisites 1–3, then writes the football.json adapter on the 03.7
  harness. It amends ADR-022 (the guard) and ADR-028 (the host rule).
- The debt row "Staged payloads and purge" closes with prerequisite 1.
- If the owner rejects D1, the product stays synthetic and 03.10 closes Stage 03.

## References

- [ADR-018](ADR-018-source-provenance-and-licence-gate.md),
  [ADR-022](ADR-022-ingestion-contract-runs-and-staging.md),
  [ADR-025](ADR-025-source-references-on-the-match-resource.md),
  [ADR-026](ADR-026-coverage-quality-and-edition-certification.md),
  [ADR-028](ADR-028-http-provider-harness-and-backfill.md)
- CC0 1.0: <https://creativecommons.org/publicdomain/zero/1.0/>
- <https://github.com/openfootball/football.json>,
  <https://www.wikidata.org/wiki/Wikidata:Licensing>,
  <https://github.com/statsbomb/open-data/blob/master/LICENSE.pdf>
