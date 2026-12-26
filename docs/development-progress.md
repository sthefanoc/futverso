# Development progress

Last updated: 2026-12-26 (03.8c merged; first openfootball run attempted, failed with `SOURCE_UNAVAILABLE` in the agent sandbox; a successful run is still pending).

## Status legend

| Status | Meaning |
|---|---|
| Planned | Scoped, not started. |
| In Progress | Being implemented on a branch. |
| In Review | Pull request open, awaiting owner review. |
| Changes Requested | Review asked for changes. |
| Blocked | Waiting on a decision or external dependency. |
| Merged | Pull request merged into `staging`. |
| Completed | Stage closed: all tasks merged and acceptance criteria verified. |

## Stages

| Stage | Product delivered | Depends on | Status |
|---|---|---|---|
| 01 | Runnable setup, CI and documentation | — | Completed (2026-12-23, [checklist](#stage-01-acceptance-checklist)) |
| 02 | Domain model and regulations | 01 | Completed (2026-12-24, [checklist](#stage-02-acceptance-checklist)) |
| 03 | Historical ingestion, updates and reconciliation | 02 | In Progress |
| 04 | Standings API and snapshots | 03 | Planned |
| 05 | Public comparator | 04 | Planned |
| 06 | Deterministic simulator | 04, 05 | Planned |
| 07 | Models, backtests and Monte Carlo | 03, 06 | Planned |
| 08 | Accounts, predictions and survival games | 03, 04 (independent of 07) | Planned |
| 09 | Traceable AI queries | 05, 07 (predictions optional) | Planned |
| 10 | Original classic fantasy | 08, authorized individual coverage | Planned |

Source: [00-architecture.md §8](00-architecture.md).

## Stage 01 tasks

| Task | Scope | Depends on | Status | PR |
|---|---|---|---|---|
| 01.1 | Backend API foundation (`apps/api`): settings, logging, request IDs, Problem Details, async DB session, health/version, async Alembic baseline, OpenAPI export, Makefile, ADR-001/002/003/011/013 | — | Merged (2026-12-21, merge commit `081f845`) | [#3](https://github.com/sthefanoc/futverso/pull/3) |
| 01.2 | API CI (lock check, lint, types, unit, PostgreSQL 17 integration, migrations zero→head, OpenAPI check, secrets scan, dependency audit) and Dependabot, ADR-014 | 01.1 | Merged (2026-12-21, merge commit `ce5203e`; CI verified by [run 50702958575](https://github.com/sthefanoc/futverso/actions/runs/50702958575)) | [#4](https://github.com/sthefanoc/futverso/pull/4) |
| 01.3 | API Dockerfile, Docker Compose (api, postgres 17, redis 8, one-shot migration), Makefile `dev`/`down`/`build`/`logs`/`ps`/`dev-migrate`/`clean-volumes`/`seed-demo`, CI `container` job, ADR-015 | 01.1 | Merged (2026-12-21, merge commit `6c7fd9e`; CI [run 50706248421](https://github.com/sthefanoc/futverso/actions/runs/50706248421)) | [#5](https://github.com/sthefanoc/futverso/pull/5) |
| 01.4a | pnpm workspace (Node 26, pnpm 12.30.1), generated TypeScript client in `packages/api-client`, Next.js web app in `apps/web` with an API status page and a same-origin API proxy, Vitest and Playwright/axe tests, `-web` Make targets, CI `web` and `web-e2e` jobs, Dependabot npm, ADR-004 | 01.1, 01.3 | Merged (2026-12-21, merge commit `8423ef9`; staging CI [run 50851836017](https://github.com/sthefanoc/futverso/actions/runs/50851836017)) | [#7](https://github.com/sthefanoc/futverso/pull/7) |
| 01.4b | Web container image (standalone output, non-root) and `web` service in Compose, CI `web-container` job (build and standalone smoke test), Dependabot for the web base image | 01.4a | Merged (2026-12-23, merge commit `01f67d1`; staging CI [run 51223705931](https://github.com/sthefanoc/futverso/actions/runs/51223705931)) | [#9](https://github.com/sthefanoc/futverso/pull/9) |
| 01.5a | Celery 5.7 worker and beat (Redis broker, JSON only, at-least-once, single beat with a heartbeat), `futverso.system.ping` smoke task and `worker_smoke` CLI, Compose profile `workers`, Make `dev-workers`/`worker-smoke`/`dev-worker`, Redis service in the CI `integration` job, ADR-005 | 01.3 | Merged (2026-12-23, merge commit `5731baf`; staging CI [run 51329406465](https://github.com/sthefanoc/futverso/actions/runs/51329406465)) | [#12](https://github.com/sthefanoc/futverso/pull/12) |
| 01.5b | CI `compose-smoke` job (`make compose-smoke`, `scripts/compose-smoke.sh`: the whole stack with workers, persistence across restart, Redis outage), README clean-clone pass, Stage 01 acceptance checklist and closure | 01.5a | Merged (2026-12-23, `da7e6ff`) | [#13](https://github.com/sthefanoc/futverso/pull/13) |

## Stage 02 tasks

| Task | Scope | Depends on | Status | PR |
|---|---|---|---|---|
| 02.1a | Catalog schema: `competition`, `ruleset` (immutable, config schema v1, checksum), `season`, `club`, `club_alias`; one migration with the immutability trigger; `modules/catalog` models, repository and write services; naming-convention change; ADR-006, ADR-007; `docs/data-model.md` | 01 | Merged (2026-12-23, `12fad93`) | [#17](https://github.com/sthefanoc/futverso/pull/17) |
| 02.1b | Keyset pagination contract (ADR-016) and the read-only catalog API: competitions, seasons, season detail with its ruleset, clubs, club detail with aliases; OpenAPI and TypeScript client | 02.1a | Merged (2026-12-23, `5880ab2`) | [#18](https://github.com/sthefanoc/futverso/pull/18) |
| 02.2a | Competition structure schema: `stage` (ruleset override through a composite FK), `participation` (status, never deleted), `stage_membership` (groups as `group_code`), `round`, `venue`; write services; `check_season_structure` (advancement targets); ADR-017 | 02.1b | Merged (2026-12-23, `3ad6ff4`) | [#20](https://github.com/sthefanoc/futverso/pull/20) |
| 02.2b | `GET /seasons/{id}/stages` and `GET /stages/{id}/rounds` on the ADR-016 contract; OpenAPI and TypeScript client | 02.2a | Merged (2026-12-23, `8ad117f`) | [#22](https://github.com/sthefanoc/futverso/pull/22) |
| 02.3a | `dataset_release`, `match`, `match_revision` (immutable; status machine; regular, extra-time and penalty scores; time precision), current-match projection checked at COMMIT; `publish_release` and the as-of read; `catalog.public` facade; ADR-008 | 02.2b | Merged | [#24](https://github.com/sthefanoc/futverso/pull/24) (`30aae7f`) |
| 02.3b | `GET /matches` and `GET /matches/{id}` on the ADR-016 contract; OpenAPI and TypeScript client | 02.3a | Merged (2026-12-23, `5a6c37e`) | [#26](https://github.com/sthefanoc/futverso/pull/26) |
| 02.4a | `source` (licence review), `source_record` (checksum, purge-only), `external_mapping` (reviewed lifecycle), guard triggers; the `publish_release` licence gate; `club_alias.source_id`, `match_revision.source_record_id`; finished → awarded correction-only; ADR-018 | 02.3b | Merged (2026-12-23, `76a140e`, [staging run 51426496429](https://github.com/sthefanoc/futverso/actions/runs/51426496429)) | [#28](https://github.com/sthefanoc/futverso/pull/28) |
| 02.4b | `point_adjustment` (stage-scoped, ±99, supersede/revoke lineage, as-of reads) published through `dataset_release`; `outbox_event` in `core/events.py` with one `data.changed` event per release; ADR-019, ADR-020 | 02.4a | Merged (2026-12-23, `6c9708c`, [staging run 51431431971](https://github.com/sthefanoc/futverso/actions/runs/51431431971)) | [#30](https://github.com/sthefanoc/futverso/pull/30) |
| 02.5a | Admin CLI (`import-rules`, `validate-rules` with the structure check, `map-club`, `add-adjustment`, `seed-demo`; `--dry-run`, `--actor`, JSON output and audit line); a deterministic, idempotent synthetic seed (two editions, a playoff, 12 releases) wired to `make seed-demo` and `compose-smoke`; ADR-021 | 02.4b | Merged (2026-12-24, `3007e24`, [staging run 51469316348](https://github.com/sthefanoc/futverso/actions/runs/51469316348)) | [#32](https://github.com/sthefanoc/futverso/pull/32) |
| 02.5b | Stage 02 closure: consolidated ERD and data dictionary, deviations table, the `02-modeling-football.md` article, the acceptance checklist with evidence, debt consolidation | 02.5a | Merged (2026-12-24, `274d711`, [staging run 51472130807](https://github.com/sthefanoc/futverso/actions/runs/51472130807)) | [#34](https://github.com/sthefanoc/futverso/pull/34) |

## Stage 03 tasks

The split below was approved by the owner on 2026-12-24: 03.1
stops at staging; `source_refs` and the "zero duplicate revisions on reimport" criterion
move to 03.4, the first task that publishes ingested records. Until gate G1 only
synthetic sources can be ingested (owner decision, 2026-12-23; enforced in code by 03.1).

| Task | Scope | Depends on | Status | PR |
|---|---|---|---|---|
| 03.1 | `FootballProvider` protocol and DTOs; a synthetic CSV adapter (fictional files, no network); `ingestion_run`, `staging_record`, `ingestion_issue` with guard triggers; a resumable, idempotent staging run service; provenance batch observations; the synthetic-only guard; ADR-022 | Stage 02 | Merged (2026-12-24, `7d6b4c2`, [staging run 51494952186](https://github.com/sthefanoc/futverso/actions/runs/51494952186)) | [#37](https://github.com/sthefanoc/futverso/pull/37) |
| 03.2 | `awarded → finished` correction-only (`TRANSITIONS[awarded] = {awarded}`) | — | Merged (2026-12-24, `ce16dd3`, [staging run 51496894352](https://github.com/sthefanoc/futverso/actions/runs/51496894352)) | [#39](https://github.com/sthefanoc/futverso/pull/39) |
| 03.3a | Reconciliation engine: `staging_reconciliation` verdicts, `quarantined`/`reconciled` states, resolution through confirmed `external_mapping` only (no fuzzy merge), reconcile issues with auto-resolution, `resolve_issue`, report queries; ADR-023 | 03.1, 03.2 | Merged (2026-12-24, `86d9061`, [staging run 51565305520](https://github.com/sthefanoc/futverso/actions/runs/51565305520)) | [#41](https://github.com/sthefanoc/futverso/pull/41) |
| 03.3b | Admin CLI `ingest sync`/`reconcile`/`report`/`resolve-issue`, `map-*` mapping commands (including `map-match`) and `review-mapping`, `INGEST_FILES_DIR`, the CLI traceback debt, compose-smoke ingestion steps | 03.3a | Merged (2026-12-24, `74297cc`, [staging run 51570120524](https://github.com/sthefanoc/futverso/actions/runs/51570120524); production at `655cf3a` via [#44](https://github.com/sthefanoc/futverso/pull/44)) | [#43](https://github.com/sthefanoc/futverso/pull/43) |
| 03.4a | Publication: `ingest approve` → one `publish_release(cause=ingestion)` per batch, verdicts re-derived (`PLAN_STALE` refuses the batch), `--expect-plan`, `--dry-run`; auto-confirmed match mappings; `published` state with `published_version`; recovery after an interrupted approval; `ing-` slots reserved; structure check report; ADR-024 | 03.3b | Merged (2026-12-24, `aaa8b45`, [staging run 51578158509](https://github.com/sthefanoc/futverso/actions/runs/51578158509)) | [#45](https://github.com/sthefanoc/futverso/pull/45) |
| 03.4b | `source_refs` on the match API from published revisions, display-approved sources only (OpenAPI and client); the structure-only 2033 demo season and its packaged feed; the compose-smoke approval and source-refs steps; ADR-025 | 03.4a | Merged (2026-12-24, `bdaf8b4`, [staging run 51656072911](https://github.com/sthefanoc/futverso/actions/runs/51656072911); production at `0a9d8b7` via [#49](https://github.com/sthefanoc/futverso/pull/49)) | [#48](https://github.com/sthefanoc/futverso/pull/48) |
| 03.5a | Coverage computed on read: expected fixtures from `scheduled_games_expected`, pair, home/away, round and count checks, source and ingestion health, `partial`/`blocked` with reasons and `ready_for_certification`; `coverage show`; coverage in `ingest report` and `ingest approve`; ADR-026 (decisions approved by the owner, 2026-12-24) | 03.4 | Merged (2026-12-24, `5ebb6a5`, [staging run 51686497865](https://github.com/sthefanoc/futverso/actions/runs/51686497865); production at `387efac` via [#51](https://github.com/sthefanoc/futverso/pull/51)) | [#50](https://github.com/sthefanoc/futverso/pull/50) |
| 03.5b | Certification (`coverage certify`/`revoke`, `season_certification` and the `source_coverage` snapshot, lapses with the data version), `GET /seasons/{id}/coverage`, `GET /sources`, OpenAPI and client | 03.5a | Merged (2026-12-24, `6e3a0fc`, [staging run 51694278882](https://github.com/sthefanoc/futverso/actions/runs/51694278882); production at `d7b7e6e` via [#53](https://github.com/sthefanoc/futverso/pull/53)) | [#52](https://github.com/sthefanoc/futverso/pull/52) |
| 03.6 | Scheduled jobs: Celery sync task (synthetic provider), finite retries and dead letter, worker DB session, beat windows off by default | 03.4 | Merged (2026-12-25, `ef771f7`, [staging run 51705291432](https://github.com/sthefanoc/futverso/actions/runs/51705291432); production at `74cdc9e` via [#55](https://github.com/sthefanoc/futverso/pull/55)) | [#54](https://github.com/sthefanoc/futverso/pull/54) |
| 03.7a | HTTP provider harness against a fictional `.example` feed: `HttpFetcher` (timeouts and deadline, retries with full jitter, `Retry-After`, spacing, request budget, size cap, host allow-list, key in a header), `FictionalHttpProvider`, the fictional feed app, `Retry-After` in the job countdown; ADR-028 (D1–D14 approved by the owner, 2026-12-25) | 03.4 | Merged (2026-12-25, `fa12ea6`, [staging run 51732653233](https://github.com/sthefanoc/futverso/actions/runs/51732653233); production at `7e9294a` via [#57](https://github.com/sthefanoc/futverso/pull/57)) | [#56](https://github.com/sthefanoc/futverso/pull/56) |
| 03.7b | `ingest backfill` (`--http`/`--file`, discovery, `--resume`, `--limit`, `--max-pages`, `--dry-run`), `ensure_ingestible`, the Compose `fictional-feed` service and the smoke steps | 03.7a | Merged (2026-12-25, `37e16c1`, [staging run 51739843248](https://github.com/sthefanoc/futverso/actions/runs/51739843248); production at `b2a3e73` via [#59](https://github.com/sthefanoc/futverso/pull/59)) | [#58](https://github.com/sthefanoc/futverso/pull/58) |
| G1 | **Owner licence gate**: which real sources, terms review per source, takedown procedure, staged-payload purge, what the product shows without rights, budget for any paid API (option B: free sources with an explicit licence, budget 0); ADR-029 accepted (D1–D11 approved by the owner, 2026-12-25) | 03.1 | Completed (2026-12-25, merge commit `71c12fc`, [staging run 51800553339](https://github.com/sthefanoc/futverso/actions/runs/51800553339); production at `3a57e26` via [#61](https://github.com/sthefanoc/futverso/pull/61)) | [#60](https://github.com/sthefanoc/futverso/pull/60) |
| 03.8a | Prerequisites: staged-payload purge, append-only source takedown (withheld results in match reads and coverage), the `source` CLI group, ADR-030 | G1, 03.7b | Merged (2026-12-25, `72c3542`, [staging run 51806458992](https://github.com/sthefanoc/futverso/actions/runs/51806458992); production at `f3ca4fe` via [#63](https://github.com/sthefanoc/futverso/pull/63)) | [#62](https://github.com/sthefanoc/futverso/pull/62) |
| 03.8b | openfootball `football.json` provider on the 03.7 harness, pinned commit, daily fetch limit, synthetic-only guard lifted by ADR amendment, ADR-031 (fixtures only) | 03.8a | Merged (2026-12-25, `d1dbb9d`, [staging run 51834546654](https://github.com/sthefanoc/futverso/actions/runs/51834546654); production at `843877f` via [#65](https://github.com/sthefanoc/futverso/pull/65)) | [#64](https://github.com/sthefanoc/futverso/pull/64) |
| 03.8c | Compose HTTP defaults fix, D9 attribution in coverage, openfootball runbook, first manual run (stage and reconcile only) | 03.8b | Merged (`ec69132`); the first successful manual run is pending (the attempt of 2026-12-26 failed in the agent sandbox) | [#66](https://github.com/sthefanoc/futverso/pull/66), [#67](https://github.com/sthefanoc/futverso/pull/67) |
| 03.9 | Real backfill: two complete certified editions, coverage report, attribution | 03.8, 03.5 | Planned | — |
| 03.10 | Stage 03 closure: checklist, article `03-football-data-pipelines.md`, debt | 03.9 (or 03.7b if G1 keeps the product synthetic) | Planned | — |

**03.7 completed** (2026-12-25): 03.7a merged into `staging` (#56, `fa12ea6`) and was
promoted to `production` (`7e9294a` via #57). 03.7b merged into `staging` (#58, `37e16c1`)
and was promoted to `production` (`b2a3e73` via #59).

**03.8c merged** (2026-12-26): merged into `staging` (#66, `ec69132`) and promoted to
`production` (`7abb779` via #67). 03.8 is not completed yet: the first manual run was
attempted on 2026-12-26 and failed before any response (see the evidence below); a
successful run is still pending.

**03.8b completed** (2026-12-25): merged into `staging` (#64, `d1dbb9d`) and promoted to
`production` (`843877f` via #65). 03.8 is completed once 03.8c merges and the first manual
run is recorded below.

**03.8a completed** (2026-12-25): merged into `staging` (#62, `72c3542`) and promoted to
`production` (`f3ca4fe` via #63).

**G1 completed** (2026-12-25): merged into `staging` (#60, `71c12fc`) and promoted to
`production` (`3a57e26` via #61).

**G1 approved** (2026-12-25): [ADR-029](adr/ADR-029-g1-licence-gate-and-first-sources.md)
selects openfootball `football.json` (CC0 1.0) as the first source, defers Wikidata and
rejects StatsBomb Open Data. The owner approved decisions D1–D11 with their defaults on 2026-12-25. The staged-payload purge, the
takedown suppression and the source CLI are 03.8 prerequisites.

**03.6 completed** (2026-12-25): merged into `staging` (#54, `ef771f7`) and promoted to
`production` (`74cdc9e` via #55).

**03.5 completed** (2026-12-24): 03.5a and 03.5b are merged into `staging` and promoted to
`production` (`d7b7e6e`).

Process note: [#52](https://github.com/sthefanoc/futverso/pull/52) and its promotion
[#53](https://github.com/sthefanoc/futverso/pull/53) were merged by an implementation agent
without the orchestrator's review. That review was done after the merge, in a comment on #52
(no revert needed; its only follow-up is this bookkeeping). Implementation agents never
merge; the orchestrator merges after its review.

## Pull request log

| PR | Title | Target | Status |
|---|---|---|---|
| [#1](https://github.com/sthefanoc/futverso/pull/1) | Project specifications (docs) | `staging` | Merged |
| [#2](https://github.com/sthefanoc/futverso/pull/2) | `staging` → `production` (specs and 01.1) | `production` | Merged (2026-12-21; `production` at `bf85b6e`) |
| [#3](https://github.com/sthefanoc/futverso/pull/3) | Feat add fastapi api foundation | `staging` | Merged |
| [#4](https://github.com/sthefanoc/futverso/pull/4) | Ci add api ci pipeline and dependabot | `staging` | Merged |
| [#5](https://github.com/sthefanoc/futverso/pull/5) | Feat add docker compose local stack | `staging` | Merged |
| [#6](https://github.com/sthefanoc/futverso/pull/6) | Build: bump astral-sh/uv from 0.11.32 to 0.14.0 in /apps/api (Dependabot) | `staging` | Merged (2026-12-23, `8969884`) |
| [#7](https://github.com/sthefanoc/futverso/pull/7) | Feat add nextjs web foundation | `staging` | Merged |
| [#8](https://github.com/sthefanoc/futverso/pull/8) | Build(deps-dev): bump @types/react (Dependabot) | `staging` | Closed (superseded by #11) |
| [#9](https://github.com/sthefanoc/futverso/pull/9) | Feat add web container and compose service | `staging` | Merged (2026-12-23, `01f67d1`) |
| [#10](https://github.com/sthefanoc/futverso/pull/10) | Build promote stage 01 tasks 01.2 to 01.4b to production | `production` | Merged (2026-12-23, `19fb1dc`; carried #4, #5, #7, #9 and #12) |
| [#11](https://github.com/sthefanoc/futverso/pull/11) | Build(deps): web-minor-patch group (Dependabot) | `staging` | Merged (2026-12-23, `f7245c7`) |
| [#12](https://github.com/sthefanoc/futverso/pull/12) | Feat add celery worker and beat profile | `staging` | Merged (2026-12-23, `5731baf`) |
| [#13](https://github.com/sthefanoc/futverso/pull/13) | Ci add compose smoke and close stage 01 | `staging` | Merged (2026-12-23, `da7e6ff`) |
| [#14](https://github.com/sthefanoc/futverso/pull/14) | Ci bump uv to 0.14.0 in the api pipeline | `staging` | Merged (2026-12-23, `a5dfe8a`) |
| [#15](https://github.com/sthefanoc/futverso/pull/15) | Docs mark stage 01 completed | `staging` | Merged (2026-12-23, `7ed1f24`) |
| [#16](https://github.com/sthefanoc/futverso/pull/16) | Build promote stage 01 closure to production | `production` | Merged (2026-12-23, `6639540`) |
| [#17](https://github.com/sthefanoc/futverso/pull/17) | Feat add catalog schema and immutable rulesets | `staging` | Merged (2026-12-23, `12fad93`) |
| [#18](https://github.com/sthefanoc/futverso/pull/18) | Feat add catalog read api and client | `staging` | Merged (2026-12-23, `5880ab2`) |
| [#19](https://github.com/sthefanoc/futverso/pull/19) | Build promote uv alignment and task 02.1 to production | `production` | Merged (2026-12-23, `e84ee42`) |
| [#20](https://github.com/sthefanoc/futverso/pull/20) | Feat add competition structure schema | `staging` | Merged (2026-12-23, `3ad6ff4`) |
| [#21](https://github.com/sthefanoc/futverso/pull/21) | Build promote task 02.2a to production | `production` | Merged (2026-12-23, `878a811`) |
| [#22](https://github.com/sthefanoc/futverso/pull/22) | Feat add stage and round read api | `staging` | Merged (2026-12-23, `8ad117f`) |
| [#23](https://github.com/sthefanoc/futverso/pull/23) | Build promote task 02.2b to production | `production` | Merged (2026-12-23, `320b408`) |
| [#24](https://github.com/sthefanoc/futverso/pull/24) | Feat add match revisions and dataset releases | `staging` | Merged (2026-12-23, `30aae7f`) |
| [#25](https://github.com/sthefanoc/futverso/pull/25) | Build promote task 02.3a to production | `production` | Merged (2026-12-23, `1b3c974`) |
| [#26](https://github.com/sthefanoc/futverso/pull/26) | Feat add match list api and client | `staging` | Merged (2026-12-23, `5a6c37e`) |
| [#27](https://github.com/sthefanoc/futverso/pull/27) | Build promote task 02.3b to production | `production` | Merged (2026-12-23; `production` at `278156f`) |
| [#28](https://github.com/sthefanoc/futverso/pull/28) | Feat add source provenance and licence gate | `staging` | Merged (2026-12-23, `76a140e`) |
| [#29](https://github.com/sthefanoc/futverso/pull/29) | Build promote task 02.4a to production | `production` | Merged (2026-12-23; `production` at `45fa3d9`) |
| [#30](https://github.com/sthefanoc/futverso/pull/30) | Feat add point adjustments and outbox | `staging` | Merged (2026-12-23, `6c9708c`) |
| [#31](https://github.com/sthefanoc/futverso/pull/31) | Build promote task 02.4b to production | `production` | Merged (2026-12-23; `production` at `a00e3de`) |
| [#32](https://github.com/sthefanoc/futverso/pull/32) | Feat add admin cli and demo seed | `staging` | Merged (2026-12-24, `3007e24`) |
| [#33](https://github.com/sthefanoc/futverso/pull/33) | Build promote task 02.5a to production | `production` | Merged (2026-12-24; `production` at `cc13a0f`) |
| [#34](https://github.com/sthefanoc/futverso/pull/34) | Docs close stage 02 | `staging` | Merged (2026-12-24, `274d711`) |
| [#35](https://github.com/sthefanoc/futverso/pull/35) | Docs mark stage 02 completed | `staging` | Merged (2026-12-24, `c58f430`) |
| [#36](https://github.com/sthefanoc/futverso/pull/36) | Build promote stage 02 closure to production | `production` | Merged (2026-12-24; `production` at `9ddcda2`) |
| [#37](https://github.com/sthefanoc/futverso/pull/37) | Feat add ingestion contract and staging | `staging` | Merged (2026-12-24, `7d6b4c2`) |
| [#38](https://github.com/sthefanoc/futverso/pull/38) | Build promote task 03.1 to production | `production` | Merged (2026-12-24; `production` at `6e1c0ec`) |
| [#39](https://github.com/sthefanoc/futverso/pull/39) | Fix make awarded to finished correction-only | `staging` | Merged (2026-12-24, `ce16dd3`) |
| [#40](https://github.com/sthefanoc/futverso/pull/40) | Build promote task 03.2 to production | `production` | Merged (2026-12-24; `production` at `51ee6d2`) |
| [#41](https://github.com/sthefanoc/futverso/pull/41) | Feat add staging reconciliation and quarantine | `staging` | Merged (2026-12-24, `86d9061`) |
| [#42](https://github.com/sthefanoc/futverso/pull/42) | Build promote task 03.3a to production | `production` | Merged (2026-12-24; `production` at `bc84670`) |
| [#43](https://github.com/sthefanoc/futverso/pull/43) | Feat add ingestion admin commands | `staging` | Merged (2026-12-24, `74297cc`) |
| [#44](https://github.com/sthefanoc/futverso/pull/44) | Build promote task 03.3b to production | `production` | Merged (2026-12-24; `production` at `655cf3a`) |
| [#45](https://github.com/sthefanoc/futverso/pull/45) | Feat publish ingested records with ingest approve | `staging` | Merged (2026-12-24, `aaa8b45`) |
| [#46](https://github.com/sthefanoc/futverso/pull/46) | Build promote task 03.4a to production | `production` | Merged (2026-12-24; `production` at `a7c2079`) |
| [#47](https://github.com/sthefanoc/futverso/pull/47) | Fix flaky reconciliation index test | `staging` | Merged (2026-12-24, `23338c3`, [staging run 51580402885](https://github.com/sthefanoc/futverso/actions/runs/51580402885)) |
| [#48](https://github.com/sthefanoc/futverso/pull/48) | Feat add source refs to the match api | `staging` | Merged (2026-12-24, `bdaf8b4`, [staging run 51656072911](https://github.com/sthefanoc/futverso/actions/runs/51656072911)) |
| [#49](https://github.com/sthefanoc/futverso/pull/49) | Build promote task 03.4b to production | `production` | Merged (2026-12-24; `production` at `0a9d8b7`) |
| [#50](https://github.com/sthefanoc/futverso/pull/50) | Feat add coverage and quality checks | `staging` | Merged (2026-12-24, `5ebb6a5`, [staging run 51686497865](https://github.com/sthefanoc/futverso/actions/runs/51686497865)) |
| [#51](https://github.com/sthefanoc/futverso/pull/51) | Build promote task 03.5a to production | `production` | Merged (2026-12-24; `production` at `387efac`) |
| [#52](https://github.com/sthefanoc/futverso/pull/52) | Feat add edition certification and coverage api | `staging` | Merged (2026-12-24, `6e3a0fc`, [staging run 51694278882](https://github.com/sthefanoc/futverso/actions/runs/51694278882)) |
| [#53](https://github.com/sthefanoc/futverso/pull/53) | Build promote task 03.5b to production | `production` | Merged (2026-12-24; `production` at `d7b7e6e`) |
| [#54](https://github.com/sthefanoc/futverso/pull/54) | Feat add scheduled ingestion sync | `staging` | Merged (2026-12-25, `ef771f7`, [staging run 51705291432](https://github.com/sthefanoc/futverso/actions/runs/51705291432)) |
| [#55](https://github.com/sthefanoc/futverso/pull/55) | Build promote task 03.6 to production | `production` | Merged (2026-12-25; `production` at `74cdc9e`) |
| [#56](https://github.com/sthefanoc/futverso/pull/56) | Feat add http provider harness | `staging` | Merged (2026-12-25, `fa12ea6`, [staging run 51732653233](https://github.com/sthefanoc/futverso/actions/runs/51732653233)) |
| [#57](https://github.com/sthefanoc/futverso/pull/57) | Build promote task 03.7a to production | `production` | Merged (2026-12-25; `production` at `7e9294a`) |
| [#58](https://github.com/sthefanoc/futverso/pull/58) | Feat add ingestion backfill command | `staging` | Merged (2026-12-25, `37e16c1`, [staging run 51739843248](https://github.com/sthefanoc/futverso/actions/runs/51739843248)) |
| [#59](https://github.com/sthefanoc/futverso/pull/59) | Build promote task 03.7b to production | `production` | Merged (2026-12-25; `production` at `b2a3e73`) |
| [#60](https://github.com/sthefanoc/futverso/pull/60) | Docs add g1 licence gate decision | `staging` | Merged (2026-12-25, `71c12fc`, [staging run 51800553339](https://github.com/sthefanoc/futverso/actions/runs/51800553339)) |
| [#61](https://github.com/sthefanoc/futverso/pull/61) | Build promote gate g1 to production | `production` | Merged (2026-12-25; `production` at `3a57e26`) |
| [#62](https://github.com/sthefanoc/futverso/pull/62) | Feat add source takedown and staged payload purge | `staging` | Merged (2026-12-25, `72c3542`, [staging run 51806458992](https://github.com/sthefanoc/futverso/actions/runs/51806458992)) |
| [#63](https://github.com/sthefanoc/futverso/pull/63) | Build promote task 03.8a to production | `production` | Merged (2026-12-25; `production` at `f3ca4fe`) |
| [#64](https://github.com/sthefanoc/futverso/pull/64) | Feat add openfootball adapter | `staging` | Merged (2026-12-25, `d1dbb9d`, [staging run 51834546654](https://github.com/sthefanoc/futverso/actions/runs/51834546654)) |
| [#65](https://github.com/sthefanoc/futverso/pull/65) | Build promote task 03.8b to production | `production` | Merged (2026-12-25; `production` at `843877f`) |
| [#66](https://github.com/sthefanoc/futverso/pull/66) | Feat add openfootball first run procedure | `staging` | Merged (2026-12-26, `ec69132`, [staging run 51882889536](https://github.com/sthefanoc/futverso/actions/runs/51882889536); `integration` rerun once after a timing flake) |
| [#67](https://github.com/sthefanoc/futverso/pull/67) | Build promote task 03.8c to production | `production` | Merged (2026-12-26; `production` at `7abb779`) |

## Validation results (task 01.1)

Run locally on 2026-12-20 with Python 3.13.18, uv 0.11.32 and PostgreSQL 16.15.

| Check | Command | Result |
|---|---|---|
| Lockfile | `cd apps/api && uv lock --check` | Pass |
| Install | `make setup` | Pass |
| Lint and types | `make lint` | Pass (Ruff clean, Pyright 0 errors) |
| Unit + API tests | `make test` | 101 passed, 10 deselected |
| Integration tests | `FUTVERSO_REQUIRE_DB=1 make test-integration` | 10 passed |
| All tests + coverage | `make test-all` | 111 passed, 97.35% coverage |
| OpenAPI sync | `make openapi-check` | Pass |
| Migrations | `make migrate` on an empty database | Pass (baseline applied) |
| Manual smoke | `make dev-api` + curl | Pass (output in PR #3) |

## Validation results (task 01.2)

### Local

Run on 2026-12-21 with Python 3.13.18, uv 0.11.32, `UV_LOCKED=1`, on a freshly created
UTF-8 PostgreSQL 16.15 cluster on `127.0.0.1` (no PostgreSQL 17 or Docker in the sandbox).

| Check | Command | Result |
|---|---|---|
| Lockfile | `make lock-check` | Pass |
| Install | `make setup` | Pass |
| Lint and types | `make lint` | Pass (Ruff clean, 37 files formatted, Pyright 0 errors) |
| Unit + API tests | `make test` | 101 passed, 10 deselected |
| OpenAPI sync | `make openapi-check` | Pass (up to date) |
| Migrations | `make migrate` on an empty database | Pass (baseline applied) |
| Model/schema drift | `make migrate-check` | Pass (no new upgrade operations) |
| Integration tests | `FUTVERSO_REQUIRE_DB=1 make test-integration` | 10 passed, 0 skipped |
| All tests + coverage | `FUTVERSO_REQUIRE_DB=1 make test-all` | 111 passed, 97.35% coverage |
| Secrets scan | `make secrets-scan` (gitleaks 8.30.1, checksum-verified) | No leaks; full history (34 commits scanned) in about 0.2 s; no allowlist needed |
| Dependency audit | `make audit` | Not runnable here: the sandbox proxy blocks `api.osv.dev` (exit 2, which also proves an outage fails the target). Behavior verified against a local mock OSV server: exit 0 when clean, exit 1 on findings, 46 packages audited including dev (29 with `--no-dev`). |
| Workflow lint | `actionlint` 1.7.12 with shellcheck 0.12.0 | 0 findings |
| Workflow security | `zizmor --offline` 1.33.1 (regular and pedantic personas) | 0 findings; `unpinned-images` on `postgres:17` ignored inline with justification |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass |
| Negative: stale OpenAPI | changed a route summary, `make openapi-check` | Failed as expected (reverted) |
| Negative: model drift | added a scratch table to `Base.metadata`, `make migrate-check` | Failed as expected with `add_table` (reverted) |
| Negative: planted secret | `gitleaks dir` on a temporary file with a fake AWS key | 2 leaks detected, exit 1 (file deleted) |

### GitHub Actions

| Run | Head | Result |
|---|---|---|
| [50700688716](https://github.com/sthefanoc/futverso/actions/runs/50700688716) (attempts 1 and 2), [50701169805](https://github.com/sthefanoc/futverso/actions/runs/50701169805), [50701279389](https://github.com/sthefanoc/futverso/actions/runs/50701279389), [50701448454](https://github.com/sthefanoc/futverso/actions/runs/50701448454) | PR #4 heads | Not started while the repository was private: "recent account payments have failed or your spending limit needs to be increased". `ci-ok` failed too (no false green). History only. |
| [50702770823](https://github.com/sthefanoc/futverso/actions/runs/50702770823) | `ce5203e` (push to `staging`) | Not started (same billing block, before the repository became public). |
| [50702958575](https://github.com/sthefanoc/futverso/actions/runs/50702958575) | `ce5203e` (`workflow_dispatch` on `staging`) | **Success** after the repository became public: `quality` 17 s, `unit` 20 s, `integration` 36 s, `secrets` 10 s, `ci-ok` 3 s. |

Results of run 50702958575 (from the job annotations):

| Item | Value |
|---|---|
| PostgreSQL | 17.12 (Debian 17.12-1.pgdg13+1), `server_version_num=170012`, encoding `UTF8` |
| Python / uv | 3.13.14 / 0.11.32 (`ubuntu-24.04`) |
| Unit + API tests | 101 passed, 10 deselected |
| Integration tests | 10 passed, 0 skipped |
| All tests + coverage | 111 passed, 97.35% coverage |
| Dependency audit, secrets scan, lint, OpenAPI check | Pass |

## Validation results (task 01.3)

Run locally on 2026-12-21 with Docker Engine 29.9.3, Docker Compose v5.7.1, Python 3.13.18
and uv 0.11.32. The sandbox cannot download blobs from `ghcr.io` and intercepts TLS, so the
local image builds used a sandbox-only Compose override (not committed) that substituted an
equivalent uv 0.11.32 binary for the `ghcr.io/astral-sh/uv` stage and passed the proxy CA
as the `build_ca` secret. The GitHub `container` job builds the committed Dockerfile as is.
The rows below were run on the branch before commit `ef2348e` and the independent-review
fixes; after those, `make dev` and `make dev-migrate` were re-run from a state without the
API image (both pass; the image is now built once, by the `api` service).

| Check | Command | Result |
|---|---|---|
| Lockfile / install | `make lock-check`, `make setup` | Pass |
| Lint and types | `make lint` | Pass (Ruff clean, Pyright 0 errors) |
| Unit + API tests | `make test` | 103 passed, 10 deselected (2 new exporter tests) |
| OpenAPI sync | `make openapi-check` | Pass (byte-identical) |
| Secrets scan | `make secrets-scan` (gitleaks 8.30.1) | No leaks |
| Dependency audit | `make audit` | Not runnable here (`api.osv.dev` blocked by the sandbox proxy); covered by CI |
| Dockerfile lint | hadolint v2.14.0 (`--failure-threshold warning`) | 0 findings |
| Workflow lint / security | actionlint 1.7.12 with shellcheck 0.11.0; zizmor 1.33.1 `--offline` (regular and pedantic) | 0 findings (1 existing inline ignore) |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass (`docker` and `docker-compose` accepted) |
| Compose config | `docker compose config --quiet`, with and without `.env` | Pass |
| Stack start | `cp .env.example .env && make dev` (no project image, warm build cache) | Exit 0 in 15 s; api, postgres, redis healthy; migrate exited 0 |
| Endpoints | curl `/health/live`, `/health/ready`, `/api/v1/version` | 200 ok, 200 ready, `commit` equal to `git rev-parse HEAD` |
| Migrations | `select version_num from alembic_version` | `068eed79570d` (baseline, head) |
| PostgreSQL | `select version(), current_setting('server_encoding')` | PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1), UTF8 |
| Persistence | sentinel row, `make down`, `make dev` | Row still present (table dropped afterwards) |
| Readiness without DB | `docker compose stop postgres` | `/health/ready` 503 `not_ready` in 0.015 s; `/health/live` 200; back to 200 after `start` |
| Non-root | `docker compose exec api id` | `uid=10001(futverso) gid=10001(futverso)` |
| Image | `docker image ls`, `docker history --no-trunc` | 298 MB in the local containerd store (206 MB on the CI runner); no password, proxy, secret or certificate strings in the history |
| Exporter in image | `python -m futverso.cli.openapi export` | Exit 2: "pass --output (not running from a source checkout)" |
| Host tests on Compose PostgreSQL 17 | `make migrate-check`; `FUTVERSO_REQUIRE_DB=1 make test-integration`; `FUTVERSO_REQUIRE_DB=1 make test-all` | No new upgrade operations; 10 passed, 0 skipped; 113 passed, 97.40% coverage |
| Migration failure | `migrate` with a wrong password | Exit 1, `password authentication failed`; password not in the output |
| Destructive target guard | `make clean-volumes` without `CONFIRM=yes` | Refused, exit 1 |
| Demo seed | `make seed-demo` | Printed a placeholder message (01.3); loads the fictional demo dataset since 02.5a |
| GitHub Actions | [run 50705470778](https://github.com/sthefanoc/futverso/actions/runs/50705470778) on PR #5 (`67b68db`, after the independent-review fixes) | All six jobs success: `quality`, `unit`, `integration` (PostgreSQL 17.12, 113 passed, 97.40%), `secrets`, `container` (`uid=10001, size=206 MB`), `ci-ok` |

## Validation results (task 01.4a)

Run locally on 2026-12-21 with Node 26.15.1, pnpm 12.30.1 and Chromium from the sandbox
(`PW_CHROMIUM_EXECUTABLE`; Playwright 1.66.0).

| Check | Command | Result |
|---|---|---|
| Install | `make setup-web` | Pass (frozen lockfile; no dependency build scripts pending) |
| Client drift | `make client-check` | Pass (up to date) |
| Lint, format, types | `make lint-web` | Pass (ESLint 0 errors / 0 warnings, Prettier clean, `tsc` clean in both packages) |
| Unit tests | `make test-web` | api-client 11 passed; web 67 passed (4 files) |
| Coverage (web, `lib/` + `features/`) | `make test-web` | 100% lines, 98.33% branches (threshold 80%) |
| Build | `make build-web` | Pass (Next.js 16.5.1, Turbopack): `○ /`, `○ /_not-found`, `ƒ /api/[...path]` |
| End-to-end | `make e2e-web` (no retries) | 18 passed (9 tests × desktop and mobile) in 6.4 s; axe: 0 violations |
| Audit | `make audit-web` | No known vulnerabilities (runtime and dev) |
| Workflow lint / security | actionlint with shellcheck; zizmor 1.33.1 `--offline` (regular and pedantic) | 0 findings (1 existing inline ignore) |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass |
| API regression | `make setup-api lint-api test-api openapi-check` | Pass: Pyright 0 errors, 103 passed / 10 deselected, OpenAPI up to date |

Manual check against the real stack (`make dev` with the sandbox-only override from 01.3,
then `make build-web start-web`):

| Check | Result |
|---|---|
| `GET /` | 200, `<html lang="pt-BR"`, status "API disponível" |
| `GET /api/health/ready` | 200 `{"status":"ready"}` with `x-request-id` and `cache-control: no-store` |
| `GET /api/v1/version` | 200, `commit` equal to the branch HEAD |
| `docker compose stop postgres` | `/api/health/ready` 503 `not_ready`; UI "API no ar, mas o banco de dados não respondeu"; after `start` and "Tentar novamente": "API disponível" |
| `docker compose stop api` | `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE` Problem Details; UI "Não foi possível contatar a API" with the reference code; after `start` and retry: "API disponível" |
| `curl -I /` | CSP, `nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY`, `Permissions-Policy`; no `X-Powered-By` |
| `POST /api/health/ready` | 405 `METHOD_NOT_ALLOWED` Problem Details |
| `GET /api/v1/%2e%2e/x` | 404 `NOT_FOUND` Problem Details |
| Rewrites experiment | A temporary `rewrites()` built with `API_INTERNAL_URL=…:8000` and started with `…:18099` still proxied to `:8000`; `routes-manifest.json` contained the build-time address. Not committed; motivates the Route Handler. |

GitHub Actions: [run 50806624397](https://github.com/sthefanoc/futverso/actions/runs/50806624397)
on PR #7 (`9733962`, after the independent-review fixes): all eight jobs succeeded:
`quality` 17 s, `unit` 16 s, `integration` 40 s, `secrets` 5 s, `container` 20 s, `web`
41 s, `web-e2e` 55 s, `ci-ok` 3 s. Annotations: Node 26.13.1, pnpm 12.30.1, Next.js 16.5.1,
TypeScript 5.9.3; web unit tests 11 + 67 passed, 100% lines; Playwright 18 passed with no
retries. Earlier green run before those fixes:
[50804811753](https://github.com/sthefanoc/futverso/actions/runs/50804811753) (`c33d0c2`).

## Validation results (task 01.4b)

Run locally on 2026-12-21 with Docker Engine 29.9.3, Docker Compose v5.7.1, Node 26.15.1
and pnpm 12.30.1. As in 01.3, the sandbox intercepts TLS and cannot download `ghcr.io`
blobs, so Compose used a sandbox-only override (not committed) that passes the proxy CA as
the `build_ca` secret to both builds and substitutes an equivalent uv 0.11.32 binary for
the API's `ghcr.io/astral-sh/uv` stage. The web Dockerfile itself needed no substitution.

| Check | Command | Result |
|---|---|---|
| Build with standalone output | `make build-web` | Pass: `○ /`, `○ /_not-found`, `ƒ /api/[...path]`; `.next/standalone/apps/web/server.js` emitted |
| Host server on a standalone build | `next start` (port 3311, API unreachable) | Warning `"next start" does not work with "output: standalone"`, then `/` 200, a `/_next/static` chunk 200, `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE` |
| Dockerfile lint | hadolint v2.14.0 (`--failure-threshold warning`) on `apps/web/Dockerfile` | 0 findings |
| Cold image build | `docker build -f apps/web/Dockerfile .` (base pulled, empty pnpm store cache) | Exit 0 in 27.9 s |
| Source-only rebuild | `page.tsx` touched, `docker compose build web` | 7 s; the dependency install layer was cached (change reverted) |
| Image size | `docker image ls` | 408 MB in the local containerd store (Node base 358 MB there; `/app` 37 MB, of which `@img/sharp-libvips` 19 MB); 288 MB on the CI runner |
| Standalone container | `docker run -e API_INTERNAL_URL=http://127.0.0.1:9` | Healthy; `/` contains `lang="pt-BR"`; `/api/health/ready` 502 `application/problem+json` with the `/api` CSP and `nosniff`; `id` uid 10001; listens on `0.0.0.0:3000` |
| Missing `API_INTERNAL_URL` | container without the variable | `/api/health/ready` 500 `PROXY_MISCONFIGURED`; the log names the variable, not a value |
| Compose config | `docker compose config --quiet`, with and without `.env` | Pass |
| Stack start | `make dev` with no volumes and no web image (warm BuildKit cache) | Exit 0 in 22 s; postgres, redis, api, web healthy; migrate exited 0 |
| Composed web | curl through `127.0.0.1:3000` | `/` 200 `lang="pt-BR"`; `/api/health/ready` 200 `{"status":"ready"}`; `/api/v1/version` `commit` equal to HEAD; a `/_next/static` CSS asset 200 |
| Headers | `curl -I /` | CSP, `nosniff`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`; no `X-Powered-By` |
| Runtime user and env | `docker compose exec web id -u`, `printenv` | 10001; `HOSTNAME=0.0.0.0`, `API_INTERNAL_URL=http://api:8000` |
| API down | `docker compose stop api` | `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE`; `web` stays healthy; 200 again after `start` |
| Database down | `docker compose stop postgres` | `/api/health/ready` 503 `{"status":"not_ready"}`; 200 again after `start` |
| Graceful stop | `docker compose stop web` | 277 ms |
| Restart | `make down`, `make dev` | Exit 0 in 16 s; all services healthy |
| Image history | `docker history --no-trunc` | No CA bundle, proxy, password or secret strings |
| CI smoke steps | the `web-container` job's checks replayed on a local port | uid 10001, healthy, `lang="pt-BR"`, `502 application/problem+json` |
| Workflow lint / security | actionlint with shellcheck 0.11.0; zizmor 1.33.1 `--offline` | 0 findings (1 existing inline ignore) |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass |
| Web regression | `make client-check lint-web test-web e2e-web` | Pass: 11 + 67 unit tests, 100% lines / 98.33% branches, 18 e2e passed (with the expected `next start` warning) |
| API regression | `make lint-api test-api openapi-check` | Pass: 103 passed, 10 deselected; OpenAPI up to date |

GitHub Actions: [run 50855199945](https://github.com/sthefanoc/futverso/actions/runs/50855199945) on PR #9 (`cdfed0d`): all nine jobs succeeded: `quality` 20 s, `unit` 15 s, `integration` 41 s, `secrets` 6 s, `container` 17 s, `web-container` 48 s (cold image build 37 s, smoke test 6 s; annotation `uid=10001, size=288 MB`), `web` 34 s, `web-e2e` 54 s, `ci-ok` 4 s.

## Validation results (task 01.5a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.11.32, Docker Engine 29.9.3 and
Docker Compose v5.7.1, Redis 8.12.2 and PostgreSQL 17.12 from Compose. Image builds used
the same sandbox-only override as 01.3/01.4b (not committed); the worker and beat reuse
the API image, so the override needed no change.

| Check | Command | Result |
|---|---|---|
| Lockfile | `make lock-check`; `uv run python -W error -c "import celery, kombu, redis"` | Pass; celery 5.7.0, kombu 5.7.0, redis-py 8.2.1, celery-types 0.26.0 |
| Lint and types | `make lint-api` | Ruff clean; Pyright 0 errors (strict `src/`, no Celery-specific ignores) |
| Unit + API tests | `make test-api` | 136 passed, 13 deselected |
| Redis round trips | `TEST_REDIS_URL=redis://127.0.0.1:6379/15 pytest tests/integration/test_worker_redis.py`, three runs | 3 passed each run (3.5 s); only kombu's shared `_kombu.binding_deadlines` key remains in DB 15 |
| All tests + coverage | `make test-all` with `TEST_DATABASE_URL`, `TEST_REDIS_URL`, `FUTVERSO_REQUIRE_DB=1`, `FUTVERSO_REQUIRE_REDIS=1` | 149 passed, 0 skipped, 97% coverage (`workers/` 91-100%) |
| OpenAPI | `make openapi-check` | Up to date (no contract change) |
| Workflow lint / security | actionlint with shellcheck 0.11.0; zizmor 1.33.1 `--offline` (default and pedantic) | 0 findings (2 inline ignores: `postgres:17`, `redis:8`) |
| Secrets | `make secrets-scan` (gitleaks 8.30.1) | No leaks |
| Compose config | `docker compose config --quiet`, with and without `--profile workers` | Pass |
| Stack with workers | `WORKER_HEARTBEAT_SECONDS=5 make dev-workers` (warm BuildKit cache) | Exit 0 in 43 s; all services healthy; worker healthy 2.1 s after start (first `inspect ping`) |
| Smoke task | `make worker-smoke` (twice) | `{"task_id": ..., "round_trip_ms": 286.52}` and `280.96` |
| Heartbeat | `make logs SERVICE=worker` | `"worker heartbeat"` JSON line every 5 s with `task_id` and `task_name`; beat logs `Sending due task system-heartbeat` |
| Healthcheck cost | `celery inspect ping` inside the worker, three runs | about 1.0-1.1 s wall, 0.94 s user CPU, 67 MB peak RSS: interval set to 60 s |
| Runtime user | `docker compose exec worker id -u`, same for beat | 10001 |
| Logs and secrets | worker, beat and api logs | JSON lines with no password (`redis://:**@...` masked); only Celery's startup banner is plain text; no task arguments or results logged |
| Redis outage | `docker compose stop redis` | `/health/ready` 200 on the API and through the web proxy; worker logs `Connection to broker lost` and retries; beat logs `Couldn't apply scheduled task` |
| Recovery | `docker compose start redis`, then `make worker-smoke` | Succeeded 7.0 s after the start command (round trip 6.07 s while the worker reconnected); a heartbeat queued during the outage was discarded as expired |
| Warm shutdown | `docker compose stop worker` | 2.2 s (`Warm shutdown (MainProcess)`) |
| `make down` | after `make dev-workers` | Worker and beat removed with the rest; no project containers left |
| `make dev` | without the profile | postgres, redis, api, web only (no worker or beat) |
| Image size | `docker image inspect` before (staging `01f67d1`) and after | 298.3 MB to 335.3 MB locally (+37 MB); 206 MB to 231 MB on the CI runner (`container` job) |

GitHub Actions: [run 51227103915](https://github.com/sthefanoc/futverso/actions/runs/51227103915) on PR #12 (`43e3b8e`): all nine jobs succeeded: `quality` 20 s, `unit` 19 s, `integration` 59 s (Redis 8.12.2, PostgreSQL 17.12; integration 13 passed; all tests 149 passed, 97.29% coverage), `secrets` 7 s, `container` 25 s (`uid=10001, size=231 MB`), `web-container` 48 s, `web` 43 s, `web-e2e` 56 s, `ci-ok` 3 s.

## Validation results (task 01.5b)

Run locally on 2026-12-23 with Docker Engine 29.9.3 and Docker Compose v5.7.1. Image
builds used the same sandbox-only override as earlier tasks (not committed), passed to the
script with `COMPOSE_SMOKE_FILES`; nothing else differs from CI.

| Check | Command | Result |
|---|---|---|
| Script lint | `shellcheck scripts/compose-smoke.sh` | Clean (one SC2337 pipefail race fixed before the first commit) |
| Workflow lint / security | actionlint 1.7.12 (with shellcheck); zizmor 1.33.1 `--offline` | 0 findings (2 inline ignores: `postgres:17`, `redis:8`) |
| Compose config | `docker compose config --quiet`, with and without `--profile workers` | Pass |
| Full smoke | `make compose-smoke` (warm build cache) | Exit 0 in 68 s: up `--wait` 20 s, worker ping 244 ms, heartbeat seen, readiness 200 during a Redis outage and ping 1 s after the restart, sentinel row kept across `down`/`up` (17 s), no default password in any log |
| `.env` overrides | `make compose-smoke` with `WEB_PORT=3100`, `API_PORT=8100`, `POSTGRES_PASSWORD` changed in a root `.env` (review item 1) | Exit 0: ports and credentials resolved from `docker compose config`; the changed password absent from the logs |
| Failure path | the script with an injected failing probe | Exit 1; `ps --all` and every service log dumped; summary marks the failed check; project containers and volumes removed |
| Isolation | `docker ps -a`, `docker volume ls` after each run | No `futverso-smoke` containers or volumes left; the `futverso` project untouched |

### README clean-clone pass

Fresh `git clone --branch staging` (`5731baf`) into a scratch directory, then the README
"Quick start with Docker" and "Workers (optional)" commands verbatim. The only deviation
is `COMPOSE_FILE=compose.yaml:<sandbox override>` for the TLS build secret, which
developers do not need.

| Command | Result |
|---|---|
| `cp .env.example .env` | Placeholders work as is |
| `make dev` | Exit 0 in 16 s (warm cache); postgres, redis, migrate (exited 0), api, web healthy |
| `curl -i http://127.0.0.1:3000/api/health/ready` | `HTTP/1.1 200 OK`, `{"status":"ready"}` |
| `curl -i http://127.0.0.1:8000/health/ready` | `HTTP/1.1 200 OK`, `{"status":"ready"}` |
| `curl -i http://127.0.0.1:8000/api/v1/version` | `{"service":"futverso-api","version":"0.1.0","commit":"5731baf92d5776485d51c676c28789ee911aa834"}` |
| browse `http://localhost:3000` | `GET /` served `lang="pt-BR"` |
| `make logs SERVICE=api` | Single-line JSON with `request_id` |
| `make dev-workers` | Exit 0 in 5 s; worker and beat healthy |
| `make worker-smoke` | `{"task_id": "6cb2b4e1-...", "round_trip_ms": 244.6}` |
| `make down`, `make ps` | Every container removed, volumes kept; `make clean-volumes CONFIRM=yes` removed them afterwards |
| `make setup-api`, `make lint-api`, `make test-api` | Ruff clean, Pyright 0 errors, 136 passed |

No README drift was found; the status paragraph, the Make targets table and the CI table
were updated for `compose-smoke`.

GitHub Actions: [run 51331057619](https://github.com/sthefanoc/futverso/actions/runs/51331057619) on PR #13 (`08b2d61`)
failed in `compose-smoke` only: Compose v2.38.2 on the runner refuses `up --wait` because
the beat's healthcheck was disabled ("container ... has no healthcheck configured"), which
Compose v5.7.1 accepts. Fixed in `bd20e9a` (beat checks its schedule file).
[Run 51331916060](https://github.com/sthefanoc/futverso/actions/runs/51331916060) on `bd20e9a`: all ten jobs succeeded:
`quality` 21 s, `unit` 14 s, `integration` 50 s, `secrets` 7 s, `container` 19 s,
`web-container` 51 s, `web` 36 s, `web-e2e` 51 s, `compose-smoke` 87 s (Docker 28.0.4,
Compose v2.38.2; pull 8 s, cold build 29 s, up `--wait` 15 s, worker ping 232 ms,
heartbeat seen, Redis outage passed, persistence across `down`/`up` 16 s), `ci-ok` 4 s.
After the review fixes, [run 51332968603](https://github.com/sthefanoc/futverso/actions/runs/51332968603)
on `2b5a6d7`: all ten jobs succeeded (`compose-smoke` 96 s: configuration resolved to web
:3000 and api :8000, cold build 31 s, up `--wait` 17 s, worker ping 254 ms, persistence
cycle 18 s).

## Stage 01 acceptance checklist

Criteria from [01-setup.md](01-setup.md) ("Testes e aceitação" and "Artigo e
entregáveis"). Status: all met; Stage 01 is **Completed** (PR #13 merged as `da7e6ff`; `CI` on `staging`
`da7e6ff`, run [51344750829](https://github.com/sthefanoc/futverso/actions/runs/51344750829): all ten jobs succeeded).

| Criterion | Evidence |
|---|---|
| Clean clone + README commands bring up API, web and Postgres | README clean-clone pass above; CI `compose-smoke` ([run 51331916060](https://github.com/sthefanoc/futverso/actions/runs/51331916060)) |
| Migrations reach head on an empty database | CI `integration` steps "Migrate an empty database to head" and "Models match the migrated schema"; Compose `migrate` service; `tests/integration/test_migrations.py::test_upgrade_downgrade_upgrade_round_trip`; `compose-smoke` "migrations at head" |
| Restart keeps data | `compose-smoke` "persistence across restart" (sentinel row survives `down`/`up`); 01.3 manual check |
| Readiness fails in a controlled way without the database; liveness stays 200 | `tests/api/test_health.py` (`test_liveness_ok_while_database_unreachable`, `test_readiness_times_out`, `test_readiness_times_out_on_hanging_server`, `test_readiness_failure_logs_without_secrets`); 01.3 manual check (503 with PostgreSQL stopped) |
| Logs have `request_id` and no secret | `tests/unit/test_logging.py`, `tests/unit/test_request_id.py`, `tests/unit/test_worker_logging.py`, `test_readiness_failure_logs_without_secrets`; `compose-smoke` "no secrets in logs" |
| Error contracts cover 404 and 422 | `tests/api/test_errors.py` (`test_unknown_route_is_404_problem`, `test_validation_error_is_422_without_input`), `tests/unit/test_errors.py` |
| TypeScript client compiles from the schema | CI `web`: `make client-check`, `make lint-web` (`tsc`); `packages/api-client` generated from `apps/api/openapi.json` (ADR-013) |
| CI verifies lint, types, tests, build and lockfiles | Ten jobs in [run 51331916060](https://github.com/sthefanoc/futverso/actions/runs/51331916060): `quality` (lock check, Ruff, Pyright, OpenAPI, audit), `unit`, `integration`, `secrets`, `container`, `web-container`, `web` (frozen lockfile, client check, ESLint, Prettier, `tsc`, Vitest, build, audit), `web-e2e`, `compose-smoke`, `ci-ok` |
| A test proves the session is closed after the request and rolled back after an error | `tests/api/test_session_dependency.py` (`test_session_closed_without_rollback_on_success`, `test_session_rolled_back_and_closed_on_error`); `tests/integration/test_app_database.py::test_session_closed_on_success_and_error` |
| Local deploy smoke | `make compose-smoke` locally and in CI (above) |
| No dependency on sports data sources | No sports-data provider, client or URL in `apps/`, `packages/`, `compose.yaml` or the lockfiles (grep for known provider names); no football data in the repository |
| Deliverables: ADR-001 to 005 and 011, README, scripts, blog | [ADR-001](adr/ADR-001-fastapi-backend.md), [002](adr/ADR-002-modular-monolith-monorepo-postgresql.md), [003](adr/ADR-003-sqlalchemy-async-psycopg-alembic-pydantic.md), [004](adr/ADR-004-nextjs-react-typescript-frontend.md), [005](adr/ADR-005-redis-celery-jobs-single-beat.md), [011](adr/ADR-011-reproducible-builds-and-runtime-versions.md) (plus 013, 014, 015); `README.md`; `Makefile` (setup, dev, down, migrate, test, lint, openapi, seed-demo, build); [`docs/blog/01-fastapi-foundation.md`](blog/01-fastapi-foundation.md) ("From Django to FastAPI: building a modular football platform") and five more Stage 01 posts |

Spec implementation steps 1-6 are covered by tasks 01.1 (steps 1-2), 01.3 and 01.4b
(step 3), 01.4a (step 4), 01.5a (step 5) and 01.2, 01.4a, 01.4b and 01.5b (step 6). The
spec's "smoke docker compose em staging" runs on every pull request and every push to
`staging` and `production`.

## Pending decisions

Copied from [00-architecture.md §9](00-architecture.md): name/domain/brand; repository and
path; code license; monthly budget and hosting provider; data licenses and coverage;
official annual rules; LGPD policy and email; LLM provider (Stage 09 only); fantasy weights
and economy (Stage 10).

## Technical debt and risks

Consolidated at the Stage 01 closure (task 01.5b) and again at the Stage 02 closure (task
02.5b). "Owner" means a decision for the project owner; "Orchestrator" means work the
development agents schedule. Resolved items are listed separately below.

| Item | Notes | Owner | Target |
|---|---|---|---|
| Branch protection and CodeQL | Available now that the repository is public: require `ci-ok` on `staging` and `production`, enable CodeQL. | Owner | Now (decision) |
| uv version alignment | `UV_VERSION` in `.github/workflows/api-ci.yml` must match the uv image in `apps/api/Dockerfile`. Dependabot updates only the image, so bump the variable manually with each uv PR. PR #14 moves CI and the docs to 0.14.0 together with Dependabot PR #6 (image). `uv audit` is a preview command whose flags may change with a bump. | Orchestrator | Every uv bump (manual step) |
| Python and Node patch drift | CI resolves Python 3.13.14 and Node 26.13.1; the images use 3.13.18 and 26.15.1. `.python-version` pins `3.13`, `.nvmrc` pins `26`. | Owner | Now (decision) |
| Least-privilege database roles | The Compose PostgreSQL user is the image superuser (local only). Deployed environments need separate application and migration roles (`MIGRATION_DATABASE_URL`); the application role must also lose `UPDATE`/`DELETE`/`TRUNCATE` on `ruleset` (the trigger already blocks row changes, ADR-007). | Orchestrator | First deployed environment |
| Redis AUTH and TLS | Compose Redis has no password and binds to loopback; deployed environments need AUTH and `rediss://`. Celery remote-control broadcasts (`inspect`/`control`) reach any broker client. | Orchestrator | First deployed environment |
| Worker and beat healthchecks | `celery inspect ping` costs about 1 s of CPU per probe (interval 60 s); the beat check only proves the schedule store exists; a Redis outage of more than about 3 minutes marks the worker unhealthy (intended). | Orchestrator | Revisit with metrics (deploy) |
| Beat schedule state | `/tmp/celerybeat-schedule` is lost when the container is recreated (only the countdown restarts). The 03.6 ingestion entries use a fixed interval of at most one day, so the loss only delays the next tick. | Orchestrator | Stage 03, if schedules become long-period |
| Celery banner | Worker and beat print a plain-text startup banner (passwords masked) before JSON logs. | Orchestrator | Deploy (log pipeline) |
| PostgreSQL error text | `hide_parameters=True` hides bound values, but some server messages quote input and reach logged tracebacks. Partly resolved in 02.1a: catalog services map constraint and data errors to fixed-text domain errors raised `from None`; an unmapped `IntegrityError` still propagates as is (a 500 with a generic body). | Orchestrator | Each new write path |
| Ruleset config v1 is provisional | `RulesetConfigV1` may still be amended in place while no ruleset rows exist in a shared database; after that any change is `schema_version: 2`. Stage 04 is its first consumer. | Orchestrator | Stage 04 |
| Slug renames | Slugs are public URL keys with no redirect mechanism; treat them as stable (ADR-006). | Orchestrator | Stage 05 (first public pages) |
| UUIDv4 primary keys | Random index order; UUIDv7 needs PostgreSQL 18 or Python 3.14 (ADR-006). `match_revision` (the first high-volume table, 02.3a) keeps UUIDv4: its reads go through `(match_id, version)` and `(match_id, dataset_version)`, not the primary key. | Orchestrator | Revisit at Stage 03 volumes |
| Publication lock | Every `publish_release` takes one global advisory lock, so publications are serialized (ADR-008); since 02.4b it also covers point adjustments (ADR-019). | Orchestrator | Partition per competition if ingestion contends (Stage 03) |
| Two-legged aggregates | Extra time and penalties on the last leg are checked against the knockout rules, but the aggregate (and away goals) is not; standings own it. | Orchestrator | Stage 04 |
| Admin CLI authentication and role | The admin CLI (ADR-021) has no authentication: whoever can run it with `DATABASE_URL` can write, and it uses the application's database role. Deployed environments need an admin or migration role, and the application role must lose `UPDATE`/`DELETE`/`TRUNCATE` on `dataset_release` and `match_revision`. The audit trail is `dataset_release.created_by` and the mapping reviewers plus a log line; ruleset imports have no persistent actor. | Orchestrator | First deployed environment (RBAC: Stage 08) |
| Outbox relay | `outbox_event` rows accumulate: no relay task, schedule, retry/backoff policy, dead-letter state or retention of delivered rows yet; delivery will be at least once (ADR-020). | Orchestrator | Stage 03/04 (first consumer) |
| Adjustment scope | Only point adjustments to one stage member: no season- or competition-wide sanctions, deducted goals or score-less forfeits (ADR-019). | Owner (domain) | Stage 04, if a regulation needs them |
| Append-only privileges | When database roles exist, the application role must lose `UPDATE`/`DELETE` on `point_adjustment` and `DELETE` on undelivered `outbox_event` rows, as for `match_revision` and `source_record` (the triggers already refuse them). | Orchestrator | First deployed environment |
| Withdrawn and excluded clubs | Participations keep `status`/`left_on` and their memberships; whether their results count is a regulation rule, not modelled yet (ruleset v2). | Orchestrator | Stage 04 |
| Group code rule is service-only | `group_code` required on `group` stages and forbidden elsewhere is checked by `add_stage_member`, not by PostgreSQL (ADR-017). | Orchestrator | Revisit if another writer appears (Stage 03) |
| Coverage schedule input | Coverage derives the schedule from `scheduled_games_expected` only (a k-fold round robin, or ties of `legs`); other formats read as `EXPECTED_NOT_ROUND_ROBIN` until a ruleset v2 (ADR-026). | Orchestrator | Stage 04 (ruleset v2), if a regulation needs it |
| Cards and player statistics | The coverage report lists `cards` and `player_stats` as `not_collected`; a ruleset whose tie-breakers need cards can never be ready for certification until they are ingested. | Orchestrator | When a source provides them (after G1) |
| Coverage of withdrawn clubs | An inactive participation among a stage's members is `INACTIVE_PARTICIPANT` (incomplete): whether its matches count is a regulation rule (see "Withdrawn and excluded clubs"). | Orchestrator | Stage 04 |
| `source_refs` on the match resource | Closed by 03.4b: derived from published revisions, display-approved sources only ([ADR-025](adr/ADR-025-source-references-on-the-match-resource.md)). | Orchestrator | Closed (03.4b) |
| Takedown requester data not stored | `source_takedown.reason` keeps a summary of the request only; who asked and how to reach them stay outside Futverso ([ADR-030](adr/ADR-030-takedown-staged-purge-and-source-cli.md)). | Owner | Accepted |
| Standings honour withholds | Stage 04 standings must leave out results a source takedown withholds, as the match API and coverage do (`provenance.public.withheld_clause`). | Orchestrator | Stage 04 |
| Raw retention not enforced | `source.raw_retention_days` is recorded but no job purges payloads older than it (ADR-029 proposes 365 for openfootball). | Orchestrator | 03.9 |
| Unlinked duplicate issues block until resolved | An open unlinked `CONFLICTING_DUPLICATE` issue holds every record of that external id in the source (verdict `held`) until a reviewer resolves it; there is no automatic release. | Orchestrator | 03.9 (review the volume at backfill scale) |
| Reconcile issue volume at backfill scale | One issue per quarantined record: a season without mappings opens one `UNRESOLVED_REFERENCES` per match (552 for a 24-club season). Reports group them by code and unmapped key; grouping storage may be needed for a full backfill. | Orchestrator | 03.9 |
| Ingestion run lock | A run holds a session-level advisory lock on a dedicated pooled connection for its whole duration (one extra connection per running run). Since 03.6 the scheduled task reuses it (a busy scope is `skipped`), the Compose worker runs `--concurrency=1`, and each task opens its own engine, so a task costs two connections while it runs. | Orchestrator | Revisit with more workers or scopes |
| Job and run row retention | Each scheduled tick adds one `ingestion_run` (0 staged when nothing changed) and one `job_run` row; neither is pruned, and coverage `scope_health` reads runs ([ADR-027](adr/ADR-027-scheduled-ingestion-jobs.md)). | Orchestrator | Before a schedule runs for weeks (03.8) |
| Match-day windows | The schedule is one fixed interval for every scope; "15 min during match windows, daily outside" and crontab entries wait for a real source's calendar. | Orchestrator | 03.8 |
| Dead-letter handling | A dead job is only re-run by a new trigger (`ingest_job` or the next tick); there is no requeue command, no `GET /jobs/{id}` and no RBAC on jobs. Nothing closes a job left `running` or `retrying` when the database fails before `finish` or a retry message is lost with Redis (the outcome is still logged as "ingestion job not recorded"); add a sweeper for stale open jobs. | Orchestrator | Stage 08 (RBAC), or earlier if operators need it |
| Job alerting | The alert for a dead job is one ERROR log line (`ingestion job dead-lettered`); nothing pages or counts them. | Orchestrator | Deploy (log pipeline and metrics) |
| Demo seed advisory lock | `seed_demo` takes its session-level advisory lock on a pooled session connection; it works only because the seed uses a single connection for the whole run. Hold the lock on a dedicated connection if the seed ever uses more than one. | Orchestrator | When the seed changes |
| Demo seed scope | Fictional only, `local`/`test` only (ADR-021); about 15 s fresh, 1.5 s again. A mapping left `proposed` by an interrupted run is not confirmed later. | Orchestrator | Accepted (demo only) |
| Seed playoff ordering | The seed ranks clubs with its own approximation (points, goal difference, goals, slug) to pick relegation and the playoff pair, not the ruleset tie-breakers. Replace it with the standings engine. | Orchestrator | Stage 04 |
| Venue scope | No capacity, no history, no club home venue (ADR-017). | Orchestrator | When a feature needs them |
| `competition.country_code` is required | Excludes international competitions until the column becomes nullable or a region code exists. | Owner | When continental competitions are in scope |
| Catalog list scope | No name or alias search on `/clubs`, no user-selectable sort, no total counts (ADR-016). Search needs a trigram or full-text index decision. | Orchestrator | When a screen needs it (Stage 05) |
| HTTP caching and rate limits | Read endpoints send no `ETag`/`Cache-Control` and the public API has no rate limit. | Orchestrator | Before a public deployment |
| Problem `type` | All problems use `about:blank` until a public problem-type URI scheme exists. | Owner (domain) | Stage 05 (public API) |
| Proxy and client IP | The web proxy does not forward `x-forwarded-for`; decide trusted proxies before per-client logic. | Orchestrator | Stage 08 (accounts, rate limits) |
| Framework-level errors on `/api` | An invalid percent-encoding or `TRACE` gets a plain-text 500 from Next.js before the Route Handler; nothing reaches the API. | Orchestrator | Stage 05 |
| Web CSP | `script-src 'unsafe-inline'` (Next.js inline bootstrap); a nonce CSP needs dynamic rendering. | Orchestrator | Stage 05 |
| Image sizes | API image 231 MB, web image 288 MB on the CI runner (mostly the Debian/Node slim bases; `sharp`/libvips 19 MB traced but unused). | Orchestrator | First deployed environment |
| Web image on arm64 | Built and tested on linux/amd64 only. | Orchestrator | When an arm64 host is used |
| `compose-smoke` without a layer cache | Cold builds on every run (about 25 s on the runner today). Revisit if the job exceeds about 6 minutes. | Orchestrator | When the job gets slow |
| `postgres:17` / `redis:8` in CI vs pinned in Compose | CI floats on the major tags (security minors, ADR-014); Compose pins by digest. Versions can differ briefly. | Orchestrator | Accepted |
| Manual version bumps | `HADOLINT_IMAGE` in the workflow and `hatchling==1.33.0` are not updated by Dependabot; PostgreSQL/Redis majors and Python minors are ignored on purpose (dump/restore, see README). | Orchestrator | Ongoing |
| Dependabot and the pnpm cooldown | A lockfile refresh can pull a transitive dependency younger than `minimumReleaseAge`; pnpm rejects it and the PR goes red (fails safe). The cooldown also delays security fixes (`minimumReleaseAgeExclude`). | Orchestrator | Ongoing |
| TypeScript 6/7 and ESLint 10 | Blocked by `eslint-config-next` peer ranges; Dependabot ignores both majors. | Orchestrator | When `eslint-config-next` supports them |
| Docker Hub rate limits | Anonymous pulls of `python`/`node`/`postgres`/`redis` can hit 429 locally and in CI; the smoke script retries with backoff. | Orchestrator | Accepted |
| Playwright browsers in CI | `web-e2e` downloads Chromium on every run (no cache). | Orchestrator | When the job gets slow |
| Docs layout | Specs live at `docs/NN-*.md`, while 00 §4 shows `docs/{adr,architecture,stages,blog}/`. | Orchestrator | Deferred |
| Workflow file name | The workflow is named "CI" but the file is still `api-ci.yml`. | Orchestrator | Deferred (keeps run history) |
| Small tooling notes | `make test-all` is API-only; `API_INTERNAL_URL` is a Make variable, not read from `.env`; `make dev-web` and the web container share port 3000; `next start` warns about standalone output (works); npm prints an `allowScripts` warning when installing pnpm in the web image; Corepack is not bundled with Node 26; uvicorn `--reload` prints a few plain-text lines; `server-only` is not used. | Orchestrator | Accepted |
| Deferred features | shadcn/ui and ECharts (ADR-004) until a screen needs them; an HTTP client in the lifespan (01-setup step 2) until a feature needs one. Since 03.7a httpx is a runtime dependency, but each HTTP provider still opens its own client (no lifespan client). | Orchestrator | Stage 03 / Stage 05 |
| Shared HTTP quota | Partly resolved in 03.8b: a real source's scope is fetched at most once per 24 h, checked in the database (`FETCH_TOO_SOON`, [ADR-031](adr/ADR-031-openfootball-adapter.md)). The fictional feed's budget and spacing are still per provider instance ([ADR-028](adr/ADR-028-http-provider-harness-and-backfill.md), D6). | Orchestrator | Before a second real HTTP source |
| ETag / conditional fetch | Not needed while real URLs are pinned to a commit (03.8b, ADR-031): the content at a pin never changes. Revisit for an unpinned source (D7). | Orchestrator | Accepted while pinned |
| Scheduled HTTP scopes | `INGEST_SYNC_SCOPES` stays CSV-only; the worker never builds an HTTP provider (D10), and since 03.8b its synthetic CSV provider refuses a real source (`PROVIDER_SOURCE_MISMATCH`). | Orchestrator | 03.9 |
| Fictional feed in the API image | `futverso.seed.fictional_feed` ships in the API image; `create_app` refuses outside `local`/`test`, and only the Compose profile `fictional-feed` starts it (D11, 03.7b). | Orchestrator | First deployed environment |
| Backfill resume semantics | `ingest backfill --resume` (03.7b) trusts the latest run of each scope, so a succeeded scheduled run counts as done (D9). A dry-run backfill holds one outer transaction across all its seasons (fine for fictional sizes). | Orchestrator | 03.9 |
| HTTP retry layering | Resolved for real sources in 03.8b (one attempt per request, one request per planned season, no scheduled HTTP scope). For the fictional feed, in-process attempts still multiply with job attempts (at most 3 × 4 requests per page per tick). | Orchestrator | When scheduled HTTP scopes exist (03.9) |
| First real run blocked in the agent sandbox | The sandbox intercepts TLS; the harness trusts certifi only (ADR-028), so a real fetch cannot run there. The first successful run needs the owner's machine or a deployed environment. | Owner | 03.8 closure |
| Coverage timing test flake | `test_statement_count_and_timing` asserts the 2032 report under 300 ms; a slow CI runner took 502 ms (staging run 51882889536, passed on rerun). Consider a looser bound or a statement-count-only assertion. | Orchestrator | 03.9 |
| Database encoding | `SQL_ASCII` clusters break psycopg 3 (text returned as bytes); Compose and CI initialize with `--encoding=UTF8`, and the README documents it. | Orchestrator | Accepted (documented) |

### Resolved during Stage 01

| Item | Resolution |
|---|---|
| OpenAPI exporter path | 01.3: outside a source checkout the exporter requires `--output`. |
| pytest-socket and containers | 01.3: tests run on the host against the Compose PostgreSQL on loopback; the runtime image has no dev dependencies. |
| Proxy body cap | PR #7: bodies are buffered under the 5 s deadline with a 1 MiB cap. |
| Redis 8 vs Valkey | Owner decision 2026-12-21: keep Redis 8. |
| Dependabot and pnpm 12 | Dependabot npm PRs (#8, then #11) were created and passed CI with the pnpm 12 lockfile. |
| CI billing block | Resolved when the repository was made public (2026-12-21). |
| Beat healthcheck and Compose v2 | 01.5b: `disable: true` broke `up --wait` on Compose v2.38; replaced with a schedule-file check. |

### Resolved during Stage 02

| Item | Resolution |
|---|---|
| Structure check had no runner | 02.5a: `validate-rules --season COMPETITION/LABEL` runs `check_season_structure`; the remaining part is the "Structure check after ingestion" row. |
| No write path for operators | 02.5a: the admin CLI (`import-rules`, `map-club`, `add-adjustment`, `seed-demo`, with `--dry-run`) calls the domain services; authentication is the "Admin CLI authentication and role" row. |
| `finished → awarded` outside corrections | 02.4a: `TRANSITIONS[finished]` is `{finished}`; awarding a played match needs `cause=correction` (owner decision 2026-12-23). |
| `seed-demo` was a placeholder | 02.5a: `make seed-demo` loads the fictional dataset; `compose-smoke` runs it twice. |
| Unmapped constraint failures in the CLI | 02.5a review: exit 1 `CONSTRAINT_VIOLATION`, not exit 3. |

### Resolved during Stage 03

| Item | Resolution |
|---|---|
| `awarded → finished` outside corrections | 03.2: `TRANSITIONS[awarded]` is `{awarded}`; turning an award back into a played result needs `cause=correction` (owner decision 2026-12-23; ADR-008 amendment). |
| Structure check after ingestion | 03.4a: `ingest approve` reports `check_season_structure` for each season it touches (`seasons[*].structure_issues`); issues are reported, not blocking. |
| Admin CLI unexpected errors | 03.3b: an unexpected exception exits 3 with `INTERNAL_ERROR` and fixed text, invalid settings exit 3 with `SETTINGS_INVALID`; no traceback or message, the audit line carries the exception type only (ADR-021 amendment). |
| A proposed club mapping could not be confirmed later | 03.3b: `review-mapping ID --decision confirm|reject`, and `map-*` again with `--confirm` confirms the same proposed mapping. |
| Ingestion runs could not use the CLI's sessions | 03.3b: the scope lock accepts a session bound to a connection (it takes the lock from that connection's engine). |
| Compose HTTP defaults outside local | 03.8c: the `api` service's `INGEST_HTTP_*` defaults are blank (off), so the API starts with `APP_ENV=staging`; `make ingest-backfill` and the smoke pass the fictional values per command (`docker compose exec -e`), and the smoke step "api settings outside local" guards it (ADR-015 note). |
| Staged payloads and purge | 03.8a: `source purge --staged` drops `staging_record.normalized_payload` once (the checksum stays, a trigger allows nothing else); purged records are skipped by reconciliation and approval and staged again when re-observed ([ADR-030](adr/ADR-030-takedown-staged-purge-and-source-cli.md)). |
| Celery poison messages | 03.6: the `job_run.attempts` counter ends a message that keeps killing its worker as `dead` (`ATTEMPTS_EXHAUSTED`) after `max_attempts + 1` deliveries; transient failures retry at most `INGEST_SYNC_MAX_RETRIES` times ([ADR-027](adr/ADR-027-scheduled-ingestion-jobs.md)). |
| Worker and the database | 03.6: the worker and beat wait for `postgres` and `migrate` in Compose; a task opens one session on an engine created and disposed inside its `asyncio.run()` (`workers/db.py`). |
| Async ingestion in Celery | 03.6: one `asyncio.run()` per task invocation, recorded as the ADR-005 amendment; the services stay async and shared with the CLI. |

## Owner decisions open at the Stage 01 closure

1. **Branch protection and CodeQL:** require the `ci-ok` check on `staging` and
   `production` (recommended now that `compose-smoke` is part of it), and enable CodeQL.
2. **uv alignment (Dependabot PR #6):** addressed by PR #14 (CI `UV_VERSION`, ADR-011,
   ADR-014, ADR-015, docs) together with #6 (image). Merge both together, after the 7-day
   release cooldown of uv 0.14.0 (2026-12-24 22:56 UTC).
3. **Patch pins:** pin Python (`3.13.18`) and Node (`26.15.1`) exactly in
   `.python-version` and `.nvmrc` so CI and the images match, or accept the drift.
   Recommended: pin both.

## Validation results (task 02.1a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0 and PostgreSQL 17.12 (a
throwaway `postgres:17` container with `--encoding=UTF8`) and Redis 8.

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api` | Pass (Ruff clean, Pyright strict 0 errors) |
| Lockfile and OpenAPI | `make lock-check openapi-check` | Pass; `openapi.json` unchanged |
| Migrations | `make migrate migrate-check` on an empty database | Pass; `alembic check`: no new operations |
| Round trip | `alembic downgrade 068eed79570d && alembic upgrade head` | Pass; downgrade leaves only `alembic_version`, no trigger or function |
| Full suite | `make test-all` (with `TEST_DATABASE_URL`, `TEST_REDIS_URL`) | 217 passed, 0 skipped; coverage 97% (catalog modules 94 to 100%); integration tests 37 passed in 3 consecutive runs |
| Golden checksum | `test_golden_checksum` | `df0753a2409f871d3b138ba2d89d4627e8494b084b5cdd68821bc3f68d6deafd`, matched by `jq -cS . \| tr -d '\n' \| sha256sum` on the canonical bytes |

`CI` on the PR head `4cf3707`, [run 51357351526](https://github.com/sthefanoc/futverso/actions/runs/51357351526): all ten jobs succeeded. `integration` (PostgreSQL 17.12, UTF8): 37 passed, 0 skipped; full suite 217 passed, coverage 97%; `compose-smoke` 91 s (the one-shot migration brought the Compose database to the catalog head).

## Validation results (task 02.1b)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0, PostgreSQL 17.12 and Redis 8
(throwaway containers), Node 26.15.1 and pnpm 12.30.1.

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api` | Pass (Ruff clean, Pyright strict 0 errors) |
| Lockfile | `make lock-check` | Pass (no new dependencies) |
| OpenAPI | `make openapi`, `make openapi-check` | Six catalog paths; `openapi.json` 8.8 kB → 45.2 kB (+1,474 lines) |
| Client | `make client`, `make client-check` | `schema.gen.ts` regenerated in the same commit (+720 lines); up to date |
| Migrations | `make migrate migrate-check` | Pass; no new revision |
| Full suite | `make test-all` (with `TEST_DATABASE_URL`, `TEST_REDIS_URL`) | 278 passed, 0 skipped; coverage 98%; catalog read modules (`pagination`, `queries`, `repository`, `router`, `schemas`) 100% |
| Catalog API integration | `pytest tests/integration/catalog/test_catalog_api.py` | 13 passed in 3 consecutive runs (14 after the review fix); 30 clubs walked with `limit=7`: 5 pages, every club once, in database order |
| Web | `make lint-web test-web` | Pass; 13 api-client tests, 67 workspace tests |

`CI` on the PR head `3d4573a`, [run 51362497120](https://github.com/sthefanoc/futverso/actions/runs/51362497120): all ten jobs succeeded. `integration` (PostgreSQL 17.12, UTF8): 51 passed, 0 skipped; full suite coverage 98.17%; `compose-smoke` 84 s.

Coverage now runs with `concurrency = ["thread", "greenlet"]`: SQLAlchemy's async API
executes ORM code in greenlets, and lines after a database `await` were previously
reported as missed.

## Validation results (task 02.2a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0, PostgreSQL 17.12 (a throwaway
`postgres:17` container with `--encoding=UTF8`) and Redis 8.

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api` | Pass (Ruff clean, Pyright strict 0 errors) |
| OpenAPI | `make openapi-check` | Pass; `openapi.json` unchanged (no endpoint in 02.2a) |
| Migrations | `make migrate migrate-check` on an empty database | Pass; `alembic check`: no new operations |
| Round trip | `alembic downgrade 3f9246a44bb2 && alembic upgrade head` | Pass; the downgrade leaves exactly the five catalog tables and no `uq_season_id_competition_id` (also asserted in `test_upgrade_downgrade_upgrade_round_trip`) |
| Full suite | `make test-all` (with `TEST_DATABASE_URL`, `TEST_REDIS_URL`) | 315 passed, 0 skipped; coverage 98.21%; `structure.py`, `models.py`, `repository.py` 100%, `service.py` 96% (the uncovered lines predate 02.2a) |
| Structure integration | `pytest tests/integration/catalog/test_structure_*.py tests/integration/test_migrations.py` | 27 passed in 3 consecutive runs |
| Leagues of 24, 22 and 20 clubs | `test_league_sizes_are_data[24/22/20]` | 46, 42 and 38 rounds and 24, 22 and 20 members, created from data; structure check clean |
| Group stage then knockout | `test_group_stage_then_knockout_validates_cleanly` | 16 clubs in groups A to D, two-legged quarter-finals, one-leg final, per-stage ruleset overrides; zero structure issues |
| No fixed counts | `grep -rnE '\b(38\|20)\b' apps/api/src/futverso/modules` | No match |

`CI` on the PR head `b431bec` (after the review fix), [run 51368582400](https://github.com/sthefanoc/futverso/actions/runs/51368582400): all ten jobs succeeded. `integration` (PostgreSQL 17.12, UTF8): 73 integration tests passed, 0 skipped; full suite 315 passed, coverage 98.39%; `compose-smoke` 82 s (the one-shot migration brought the Compose database to `4270b90f978f`). The first head, `e4661d8`, also passed all ten jobs ([run 51367671516](https://github.com/sthefanoc/futverso/actions/runs/51367671516)).

`CI` on `staging` after the merge of #20 (`3ad6ff4`), [run 51371427738](https://github.com/sthefanoc/futverso/actions/runs/51371427738): all ten jobs succeeded.

## Validation results (task 02.2b)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0, PostgreSQL 16.15 (a throwaway
UTF8 cluster from the PG16 binaries; CI is authoritative on 17.12), Redis 8, Node
26.15.1 and pnpm 12.30.1.

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api lint-web` | Pass (Ruff clean, Pyright strict 0 errors, ESLint and `tsc` clean) |
| Contract | `make openapi-check client-check` | Pass; `openapi.json` and `schema.gen.ts` regenerated in the same commit as the endpoints (`a9f425c`) |
| Migrations | `make migrate migrate-check` | Pass; no migration in 02.2b |
| Full suite | `make test-all` (with `TEST_DATABASE_URL`, `TEST_REDIS_URL`) | 340 passed, 0 skipped; coverage 98.46%; `queries.py`, `router.py`, `schemas.py` 100% |
| Structure API | `pytest tests/integration/catalog/test_structure_api.py tests/api/test_catalog_errors.py tests/api/test_openapi_export.py` | 57 passed in 3 consecutive runs |
| Round walk | `test_round_walk_of_a_24_club_league` | 46 rounds in 7 pages with `limit=7`, each once, in the database `ORDER BY sequence, id` order |
| Client | `make test-web` | 67 passed (15 in `packages/api-client`) |

`CI` on the PR head `7d8fecd` (after the review fix), [run 51373690134](https://github.com/sthefanoc/futverso/actions/runs/51373690134): all ten jobs succeeded (`integration` 61 s, `compose-smoke` 85 s). The first head, `026b2bd`, also passed all ten jobs ([run 51372967092](https://github.com/sthefanoc/futverso/actions/runs/51372967092)).

`CI` on `staging` after the merge of #22 (`8ad117f`), [run 51374677253](https://github.com/sthefanoc/futverso/actions/runs/51374677253): all ten jobs succeeded. Promoted to `production` by #23 (`320b408`).

## Validation results (task 02.3a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0, PostgreSQL 16.15 (a throwaway
UTF8 cluster; CI is authoritative on 17) and Redis 8.

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api` | Pass (Ruff clean, Pyright strict 0 errors) |
| Contract | `make openapi-check` | Pass; `openapi.json` unchanged (no endpoint in 02.3a) |
| Migrations | `make migrate migrate-check`; `test_migrations.py` | Pass; `f9bcbf0100bc` round trip to `4270b90f978f` and back; `alembic check` sees no drift for the deferred `use_alter` pointer, the generated sort columns or the triggers |
| Full suite | `make test-all` | 463 passed (110 integration), 0 skipped; coverage 98.65%; `modules/matches` 100% except two defensive lines of `service.py` (98%); `catalog/public.py` 100% |
| Match scenarios | `pytest tests/integration/matches tests/unit/matches` | Postponed and rescheduled, two-legged tie on penalties, one-leg final 1-1 (5-4), awarded and abandoned, idempotent re-imports, all-or-nothing releases, as-of snapshots, raw-SQL immutability, deterministic concurrency; 130 passed (with the migration and naming tests) in 3 consecutive runs |
| No fixed counts | `grep -rnE '\b(38\|20)\b' apps/api/src/futverso/modules/matches` | No match |

`CI` on `staging` after the merge of #24 (`30aae7f`), [run 51414024080](https://github.com/sthefanoc/futverso/actions/runs/51414024080): all ten jobs succeeded. Promoted to `production` by #25 (`1b3c974`).

## Validation results (task 02.3b)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0, PostgreSQL 16.15 (a throwaway
UTF8 cluster; CI is authoritative on 17), Redis 8, Node 26.15.1 and pnpm 12.30.1.

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api lint-web` | Pass (Ruff clean, Pyright strict 0 errors; ESLint, Prettier and `tsc` clean) |
| Contract | `make openapi-check client-check` | Pass; two new paths and seven new schemas (`Match`, `MatchList`, `MatchListMeta`, `MatchSide`, `Kickoff`, `ScorePair`, `RevisionRef`) |
| Migrations | `make migrate migrate-check` | Pass; no migration in 02.3b, no drift |
| Full suite | `make test-all` | 523 passed, 0 skipped; coverage 98.80%; `matches/queries.py`, `repository.py`, `router.py`, `schemas.py`, `core/pagination.py` and `catalog/public.py` 100% |
| Keyset walk | `test_walk_over_mixed_precisions_returns_each_match_once_in_db_order` | 30 matches (exact, date-only and unknown kickoffs) at `limit=7`: 5 pages, each match once, same order as `ORDER BY sort_on, sort_at, id`; unknown dates last, date-only after the timed matches of the day |
| Cursor strictness | `test_pagination_keys.py`, `test_match_errors.py` | 27 key cases (spaces, signs, non-ASCII digits, 30 February, missing microseconds, offsets other than `Z`, non-canonical UUIDs; sentinels accepted) and 10 forged or replayed cursors, all 400 |
| Stability | new API, error and key tests | 57 passed in 3 consecutive runs |
| Client | `make test-web` | 67 passed (api-client 17) |

## Owner decisions (Stage 02)

Approved by the owner on 2026-12-23:

- **Round is part of the immutable match identity.** `match.round_id` cannot change after
  creation (`trg_match_guard`), so ingestion creates rounds before matches.
- **An awarded result over a played match is a correction.** Enforced in 02.4a:
  `TRANSITIONS[finished]` is `{finished}`; only `cause=correction` may award a finished
  match.

Owner decisions approved on 2026-12-23 and implemented in 02.4a
([ADR-018](adr/ADR-018-source-provenance-and-licence-gate.md)):

1. Rejecting a source blocks new records, mappings and publications. Purging payloads
   stays allowed. Published revisions and their checksums stay. The takedown procedure is
   decided at the Stage 03 licence gate.
2. `provenance` is a leaf module (`provenance.models` imports only `core.db`).
3. Point adjustments are stage-scoped, within ±99 points (implemented in 02.4b,
   [ADR-019](adr/ADR-019-point-adjustments.md)).
4. Licence states are `pending`, `approved` and `rejected`.
5. Only `finished → awarded` becomes correction-only. Whether `awarded → finished` should
   also be correction-only stays open (decided for 02.5a below).

Owner decisions approved on 2026-12-23 for 02.5a
([ADR-021](adr/ADR-021-admin-cli-and-demo-seed.md)):

1. `source_refs` on the match resource is deferred to Stage 03.
2. The demo seed runs only in `local` and `test`.
3. `awarded → finished` becomes correction-only in a short Stage 03/04 task; 02.5a leaves
   it unchanged (owner-approved debt).
4. Stage 03 starts with synthetic adapters; the licence gate is decided before the first
   real import.

## Validation results (task 02.4a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0 and PostgreSQL 16.15 (a
throwaway UTF8 cluster; CI is authoritative on 17).

| Check | Command | Result |
|---|---|---|
| Lint and types | `ruff check`, `ruff format --check`, `pyright` on `src tests migrations` | Pass (Pyright strict 0 errors) |
| Contract | `make openapi-check` | Pass; `openapi.json` unchanged (no endpoint in 02.4a) |
| Migrations | `alembic upgrade head`, `alembic check`, `test_migrations.py` | Pass; `9f27a55eb1ca` round trip to `f9bcbf0100bc` and back; no drift for the partial unique index or the partial `match_revision` index |
| Full suite | `pytest --cov=futverso` (with `TEST_DATABASE_URL`) | 559 passed, 3 skipped (Redis, not run locally; CI runs them); coverage 98.71%; `modules/provenance` 100% except two defensive lines of `service.py` (98%) |
| Guards | `test_provenance_constraints.py` (raw SQL) | Deletes, identity changes, non-purge updates and invalid mapping transitions fail with SQLSTATE 23000; CHECKs with 23514; the partial unique index with 23505 |
| Licence gate | `test_publish_gate.py` | Ingestion without a record, unknown records, pending or display-less sources refuse the whole release; rejection keeps published revisions |
| Concurrency | `test_provenance_concurrency.py` | Review waits for an in-flight publication; a publication waits for a review and sees the rejection; 2 passed in 3 consecutive runs, no sleeps |

## Validation results (task 02.4b)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0 and PostgreSQL 16 (a throwaway
UTF8 cluster; CI is authoritative on 17).

| Check | Command | Result |
|---|---|---|
| Lint and types | `make lint-api` | Pass (Ruff, Pyright strict 0 errors) |
| Contract | `make openapi-check` | Pass; `openapi.json` and the TypeScript client unchanged (no endpoint) |
| Migrations | `alembic upgrade head`, `alembic check`, `test_migrations.py` | Pass; `00ea59b095b0` round trip to `9f27a55eb1ca` and back; no drift |
| Full suite | `pytest --cov=futverso` (with `TEST_DATABASE_URL`) | 599 passed, 3 skipped (Redis, not run locally; CI runs them); coverage 99%; `core/events.py` 100%, `matches/service.py` 99%, `matches/repository.py` 100% |
| Snapshots per version | `test_snapshots_per_version.py` | Versions 1–6 (fixtures, results, a −3 deduction, its amendment to −6 with a score correction, the revocation) read the same after the last release, revisions, adjustments and the derived points table included; row counts never decrease; one event per release |
| Atomicity | `test_outbox.py::test_a_failed_publication_leaves_no_event` | A failure on the second write leaves 0 releases, revisions, adjustments and events |
| Concurrency | `test_adjustments.py::test_concurrent_supersedes_have_one_winner`, `test_outbox.py::test_concurrent_claims_are_disjoint` | One winner and one `VERSION_CONFLICT`; two claims get disjoint sets without waiting; the 40 new tests passed in 3 consecutive runs, no sleeps |
| Claim plan | `EXPLAIN` of `events.claim_query` | `Limit → LockRows → Index Scan using ix_outbox_event_pending` |

## Validation results (task 02.5a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.14.0 and PostgreSQL 16 (a throwaway
UTF8 cluster; CI is authoritative on 17).

| Check | Command | Result |
|---|---|---|
| Lint and types | `ruff check`, `ruff format --check`, `pyright` | Pass (Pyright strict 0 errors) |
| Contract | `make openapi-check` | Pass; `openapi.json` and the TypeScript client unchanged (no endpoint) |
| Full suite | `pytest --cov=futverso` (with `TEST_DATABASE_URL`) | 656 passed (57 new), 3 skipped (Redis, not run locally; CI runs them); coverage 99%; `cli/admin.py` 100%, `cli/rules_file.py` 100%, `seed/plan.py` 100%, `seed/demo.py` 99% (three defensive branches) |
| Seed, fresh | `python -m futverso.cli.admin seed-demo` | 15.2 s; 28 clubs, 934 matches, 1,871 revisions, 12 releases, 4 adjustments, 12 outbox events, 3 rulesets, 28 confirmed mappings |
| Seed, second run | the same command again | 1.5 s; 0 releases, nothing created, the 12 steps skipped; row counts unchanged |
| Seed, dry run | `seed-demo --dry-run` on an empty database | 12 releases reported (deferred checks run by `SET CONSTRAINTS ALL IMMEDIATE`); every table still empty |
| Concurrency | `test_demo_seed.py::test_concurrent_seeds_publish_once` | Two seeds at once: one publishes versions 1–12, the other waits on the advisory lock and skips every step |
| Fiction | `test_every_country_is_zz_and_every_url_is_fictional` | Every stored country is `ZZ`; every ruleset, source, record and decision URL is `https://….example/…`; every source is synthetic |
| Structure | `validate-rules --season liga-ficticia-demo/2031` and `/2032` | Exit 0, no issues; a broken season exits 1 with `UNKNOWN_TARGET_STAGE` |
| Constraint failures | an unmapped `IntegrityError` | Exit 1 `CONSTRAINT_VIOLATION` (type only), not exit 3 (self-review fix) |
| Refusals | `APP_ENV=production seed-demo`; a non-synthetic `futverso-demo` source | Exit 3 `SEED_REFUSED`, no connection opened in the first case, nothing written in the second |
| Compose smoke | `make compose-smoke` (with the uncommitted sandbox override) | Pass, every check; new: demo seed (12 releases, 18 s in the api container), `GET /api/v1/matches?limit=5` through the web proxy (200, 5 items, `dataset_version` 12), second run (0 releases, 2 s) |

## Validation results (task 02.5b)

Docs only. Run locally on 2026-12-24 with Python 3.13.18, uv 0.14.0 and PostgreSQL 16 (a
throwaway UTF8 cluster) to gather the article's data and verify the citations below.

| Check | Command | Result |
|---|---|---|
| Migrations | `alembic upgrade head` on an empty database | 18 tables at `00ea59b095b0` |
| Seed, fresh | `python -m futverso.cli.admin seed-demo` | 14.6 s wall (13.5 s in the command); 12 releases, 934 matches, 1,871 revisions, 4 adjustments, 12 events |
| Seed, second run | the same command | 1.5 s; 0 releases, 12 steps skipped, nothing created |
| Structure | `validate-rules --season liga-ficticia-demo/2032` | exit 0, `issues: []` |
| Navigation | `uvicorn futverso.main:create_app --factory`, then `/competitions` → `/competitions/liga-ficticia-demo/seasons` → `/seasons/{id}/stages` → `/stages/{id}/rounds` → `/matches?round_id=` using only ids from responses | 200 at each step; the playoff second leg with `extra_time` 0–0, `penalties` 4–3, `revision.dataset_version` 12 |
| Citations | `grep` for every test name and file below; `gh api` for every PR, commit and run | All exist |

## Stage 02 acceptance checklist

Criteria from [02-domain.md](02-domain.md) ("Aceitação", "Índices e testes" and "Artigo").
Status: all met; Stage 02 is **Completed** (02.5b merged as `274d711`, staging run
[51472130807](https://github.com/sthefanoc/futverso/actions/runs/51472130807)). Test paths
are under `apps/api/tests/`. CI on `staging` after the last code task (02.5a, `3007e24`):
run [51469316348](https://github.com/sthefanoc/futverso/actions/runs/51469316348), all ten
jobs succeeded.

| Criterion | Evidence |
|---|---|
| ERD and dictionary updated | [data-model.md](data-model.md): consolidated "Stage 02 schema" ERD (18 tables), one dictionary section per task, "Specification deviations", "Demo seed" |
| Valid relations tested in PostgreSQL | `integration/catalog/test_catalog_constraints.py` (`test_season_ruleset_must_belong_to_the_same_competition`), `integration/catalog/test_structure_constraints.py` (`test_stage_ruleset_override_must_belong_to_the_same_competition`, `test_membership_requires_stage_and_participation_of_the_same_season`, `test_structure_unique_constraints`), `integration/matches/test_matches_constraints.py` (`test_projection_copies_must_match_the_revision`, `test_the_pointer_cannot_name_another_matchs_revision`, `test_score_checks`), `integration/matches/test_adjustments.py::test_the_supersede_trigger_and_lineage_constraints`, `integration/provenance/test_provenance_constraints.py`; CI `integration` on PostgreSQL 17 in every run |
| Invalid ruleset rejected | `unit/catalog/test_rules.py` (`test_invalid_configs_are_rejected`, `test_non_object_config_is_rejected`, `test_errors_never_echo_input_values`), `integration/catalog/test_catalog_service.py::test_invalid_ruleset_writes_nothing`, `unit/test_admin_cli.py::test_an_invalid_configuration_lists_errors_without_values` |
| No hardcoded 38 rounds | `integration/catalog/test_structure_service.py::test_league_sizes_are_data` (24, 22 and 20 clubs), `integration/catalog/test_structure_api.py::test_round_walk_of_a_24_club_league`, `unit/catalog/test_structure.py::test_plain_league_has_no_issues`, `unit/seed/test_plan.py::test_editions_and_playoff` (20 and 24 clubs, 380 and 552 fixtures); `grep -rnwE '38\|380' apps/api/src/futverso/modules` finds nothing (the numbers live only in seed data) |
| APIs navigate from competition to match | `integration/catalog/test_catalog_api.py::test_navigation_uses_only_identifiers_from_responses`, `integration/catalog/test_structure_api.py::test_navigation_from_competition_to_rounds`, `integration/matches/test_matches_api.py::test_round_filter_and_knockout_scores_are_serialized_separately`, `test_match_detail`; `compose-smoke` "matches via web proxy" on seeded data; the 02.5b walk above |
| Changes never delete revisions | `integration/matches/test_matches_constraints.py::test_history_cannot_be_rewritten`, `integration/matches/test_matches_service.py::test_postponed_match_keeps_every_revision`, `integration/matches/test_snapshots_per_version.py::test_every_version_is_reproducible`, `integration/matches/test_adjustments.py::test_adjustments_cannot_be_rewritten`, `integration/catalog/test_catalog_constraints.py::test_ruleset_rows_cannot_be_updated_or_deleted`, `integration/provenance/test_provenance_constraints.py::test_source_record_only_allows_purging_its_payload` |

"Índices e testes":

| Item | Evidence |
|---|---|
| `match(stage_id, round_id)` | `ix_match_stage_id_round_id`, `migrations/versions/20261223_f9bcbf0100bc_matches.py:265` |
| `match(home_participation_id)`, `match(away_participation_id)` | `ix_match_home_participation_id` and `ix_match_away_participation_id`, same file, lines 250–255 |
| `match_revision(match_id, dataset_version DESC)` | `uq_match_revision_match_id_dataset_version`, same file, line 389 (scanned backwards; see "Specification deviations") |
| `participation(season_id, club_id)` | `uq_participation_season_id_club_id`, `20261223_4270b90f978f_competition_structure.py:109` |
| `club_alias(normalized_name)` | `ix_club_alias_normalized_name`, `20261223_3f9246a44bb2_catalog_core.py:155` |
| `point_adjustment(stage_id, effective_at)` | `ix_point_adjustment_stage_id_effective_on`, `20261223_00ea59b095b0_point_adjustments_outbox.py:275` |
| Partial pending outbox index | `ix_outbox_event_pending … WHERE delivered_at IS NULL`, same file, line 149; `integration/test_outbox.py::test_the_claim_query_uses_the_pending_index` |
| Composite FKs for participation and round within the stage; DB checks for goals and distinct clubs | `fk_match_stage_id_home_participation_id_stage_membership`, `fk_match_round_id_stage_id_round`, `ck_match_distinct_participants`, `ck_match_revision_goals_non_negative`; `test_score_checks`, `test_membership_requires_stage_and_participation_of_the_same_season`, `integration/catalog/test_catalog_constraints.py::test_catalog_indexes_exist` |
| Homonymous clubs | `integration/catalog/test_catalog_service.py::test_homonyms_and_aliases`, `integration/catalog/test_catalog_api.py::test_homonyms_are_separate_items`, `integration/catalog/test_structure_service.py::test_venues_allow_homonyms`, `unit/seed/test_plan.py::test_homonyms_are_distinct_clubs` |
| Editions with 24/22/20 clubs | `test_league_sizes_are_data` (parametrized 24, 22, 20) |
| Rescheduled match and match without a time | `test_postponed_match_keeps_every_revision`, `unit/matches/test_rules.py::test_date_only_and_unknown_kickoffs`, `integration/matches/test_matches_api.py::test_walk_over_mixed_precisions_returns_each_match_once_in_db_order` |
| Knockout with penalties | `integration/matches/test_matches_service.py::test_two_legged_tie_decided_on_penalties`, `test_one_leg_final_and_its_rules`, `unit/matches/test_rules.py::test_valid_knockout_scores`, `test_invalid_knockout_scores` |
| Revoked adjustment | `integration/matches/test_adjustments.py` (`test_a_revocation_cannot_be_superseded`, `test_a_row_is_superseded_only_once`), `test_every_version_is_reproducible`, `integration/admin/test_admin_commands.py::test_add_amend_and_revoke_an_adjustment` |
| Snapshots per version | `test_every_version_is_reproducible` (versions 1–6, derived points included), `integration/matches/test_matches_service.py::test_stage_revisions_as_of` |
| Reviewed migration | `integration/test_migrations.py::test_upgrade_downgrade_upgrade_round_trip` and `test_single_head_descends_from_the_baseline`; CI `integration` "Models match the migrated schema" (`alembic check`); every migration reviewed in its PR (#17, #20, #24, #28, #30) |
| Synthetic seed of two editions and a playoff, no unauthorized data | `integration/admin/test_demo_seed.py` (`test_seeded_history`, `test_a_second_run_writes_nothing`, `test_every_country_is_zz_and_every_url_is_fictional`, `test_seeded_seasons_pass_the_structure_check`, `test_concurrent_seeds_publish_once`), `integration/admin/test_demo_seed_empty.py::test_dry_run_keeps_nothing`; `compose-smoke` "demo seed" and "demo seed idempotent" |

Deliverables:

| Deliverable | Evidence |
|---|---|
| ADRs | [006](adr/ADR-006-own-ids-and-source-adapters.md), [007](adr/ADR-007-versioned-immutable-rulesets.md), [008](adr/ADR-008-immutable-match-revisions-and-dataset-releases.md), [016](adr/ADR-016-list-pagination-contract.md), [017](adr/ADR-017-competition-structure.md), [018](adr/ADR-018-source-provenance-and-licence-gate.md), [019](adr/ADR-019-point-adjustments.md), [020](adr/ADR-020-transactional-outbox.md), [021](adr/ADR-021-admin-cli-and-demo-seed.md) |
| API | `GET /competitions`, `/competitions/{slug}`, `/competitions/{slug}/seasons`, `/seasons/{id}`, `/seasons/{id}/stages`, `/stages/{id}/rounds`, `/clubs`, `/clubs/{id}`, `/matches`, `/matches/{id}` (#18, #22, #26); OpenAPI and TypeScript client |
| CLI | `python -m futverso.cli.admin` `import-rules`, `validate-rules`, `map-club`, `add-adjustment`, `seed-demo` (#32) |
| Article | [`docs/blog/02-modeling-football.md`](blog/02-modeling-football.md) ("Modeling football competitions beyond a 38-round league") and eight more Stage 02 posts |

Spec body coverage: the match resource has no `source_refs` yet (owner decision
2026-12-23, deferred to Stage 03); the column-level differences are listed in
[data-model.md, "Specification deviations"](data-model.md#specification-deviations). Neither
is an acceptance criterion.

Stage 02 tasks and their merges on `staging` (all CI runs succeeded):

| Task | PR | Merge | Staging run |
|---|---|---|---|
| 02.1a | [#17](https://github.com/sthefanoc/futverso/pull/17) | `12fad93` | [51360169234](https://github.com/sthefanoc/futverso/actions/runs/51360169234) |
| 02.1b | [#18](https://github.com/sthefanoc/futverso/pull/18) | `5880ab2` | [51363908604](https://github.com/sthefanoc/futverso/actions/runs/51363908604) |
| 02.2a | [#20](https://github.com/sthefanoc/futverso/pull/20) | `3ad6ff4` | [51371427738](https://github.com/sthefanoc/futverso/actions/runs/51371427738) |
| 02.2b | [#22](https://github.com/sthefanoc/futverso/pull/22) | `8ad117f` | [51374677253](https://github.com/sthefanoc/futverso/actions/runs/51374677253) |
| 02.3a | [#24](https://github.com/sthefanoc/futverso/pull/24) | `30aae7f` | [51414024080](https://github.com/sthefanoc/futverso/actions/runs/51414024080) |
| 02.3b | [#26](https://github.com/sthefanoc/futverso/pull/26) | `5a6c37e` | [51417667279](https://github.com/sthefanoc/futverso/actions/runs/51417667279) |
| 02.4a | [#28](https://github.com/sthefanoc/futverso/pull/28) | `76a140e` | [51426496429](https://github.com/sthefanoc/futverso/actions/runs/51426496429) |
| 02.4b | [#30](https://github.com/sthefanoc/futverso/pull/30) | `6c9708c` | [51431431971](https://github.com/sthefanoc/futverso/actions/runs/51431431971) |
| 02.5a | [#32](https://github.com/sthefanoc/futverso/pull/32) | `3007e24` | [51469316348](https://github.com/sthefanoc/futverso/actions/runs/51469316348) |

## Owner decisions open at the Stage 02 closure

1. **Stage 03 licence gate (explicit decision point).** Before the first real import:
   which real sources to evaluate; a terms review of each covering storage, display,
   redistribution, derived data, ML, fantasy and attribution; the takedown procedure for
   already published revisions (deferred from ADR-018); and what the product shows if
   rights are missing. Approved on 2026-12-23: Stage 03 starts with synthetic adapters and
   this decision is taken before the first real import.
2. **Still open from Stage 01:** branch protection requiring `ci-ok` plus CodeQL, and the
   Python/Node patch pins (see "Owner decisions open at the Stage 01 closure"; its uv item
   is closed: #6 and #14 were merged on 2026-12-23).
3. **Domain scope, when a regulation needs it:** season- or competition-wide sanctions and
   nullable `competition.country_code` for continental competitions (debt table).

## Validation results (task 03.8c)

Run locally on 2026-12-25 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17), Redis and local Docker. **No real request:** the first
openfootball run is not part of this validation (N13, below); every test runs with
pytest-socket on, and the smoke refuses the real source before any connection.

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- The new and changed tests (`test_ingest_http_config`, `coverage/test_coverage_api`,
  `test_openapi_export`): 64 passed.
- `pytest --cov=futverso` with `FUTVERSO_REQUIRE_DB=1` and `FUTVERSO_REQUIRE_REDIS=1`:
  1228 passed; total coverage 99%; `coverage/schemas.py` and `coverage/service.py` 100%.
- Review fixes: the smoke also requires 0 `ingestion_run` rows for the refused real
  source; the runbook covers a succeeded run with other counts, `TOO_MANY_ISSUES` and
  `INTERNAL_ERROR`, and keeps the run's output outside the checkout.
- `make openapi` and the client generator: `CoverageSource` gains `attribution`
  (nullable); `--check` up to date after regeneration.
- `make ingest-backfill` (fictional feed, `--dry-run`) on a throwaway Compose project:
  exit 0, 3 requests; the key is not in its output.
- compose-smoke (local Docker, uncommitted sandbox build override), last on `a367465`: all
  57 checks passed (52 before, plus 5 new); images built in 26 s (cold), stack healthy in
  16 s. New and changed steps:

| Step | Result | Time |
|---|---|---|
| api settings outside local | blank `INGEST_HTTP_*` with and without `.env`; `Settings()` loads with `APP_ENV=staging` | 1 s |
| certify 2031 (changed) | API `complete/certified/0/12`, `sources[0].attribution` not null | 3 s |
| backfill dry run / over http / resume / unauthorized (changed: per-command feed settings) | unchanged results | 2 s each |
| backfill without the feed settings | exit 1, `HTTP_NOT_CONFIGURED` | <1 s |
| real source unregistered | exit 1, `UNKNOWN_SOURCE`, no request | 1 s |
| real source pending | exit 1, `SOURCE_USAGE_NOT_PERMITTED`, no request (`requests` null) | 3 s |
| real source host never reached | 0 `ingestion_run` rows for the source; no `raw.githubusercontent.com` or `openfootball/football.json` in the output or any log | <1 s |

### First openfootball run: evidence

**Attempt 1 (2026-12-26, failed before any response).** Run by the orchestrator under N13
and N14 (approved by the owner on 2026-12-26) in the agent's cloud sandbox: `staging` at
`ec69132`, actor `owner:sthefanoc`, pin `d2e7f3a19cc33c927bc094a6206e6251475cfa20`. Docker
was not running there, so the CLI and the API ran from a throwaway worktree with `uv`
against a throwaway PostgreSQL 16 cluster and Redis (same code and migrations, head
`13e1b805751d`); N13's other conditions held.

| Item | Expected | Recorded (attempt 1) |
|---|---|---|
| Source register; review | `pending`; `approved`, 6 uses | `pending`; `approved`, 6 uses |
| `GET /api/v1/sources` attribution | shown | `Match data: openfootball football.json, public domain (CC0 1.0)` |
| Requests (`result.requests`) | 1 | 1 |
| Run status; records seen / staged / rejected | `succeeded`; 380 / 380 / 0 | `failed` (`SOURCE_ERROR` / `SOURCE_UNAVAILABLE`); 0 / 0 / 0; 222 ms wall time |
| Reconciliation, unmapped keys, player fields, pins, checksum digest | 380; 20 / 1 / 1 / 38; 0; 0; recorded | not applicable (nothing staged) |
| Second run the same day | `FETCH_TOO_SOON`, 0 requests | `FETCH_TOO_SOON`, 0 requests, no new run |
| Takedown drill | rejected; purged; `withhold`; source omitted; refused | uses `[]`; 0 / 0 purged; `withhold`; omitted from `/sources`; `SOURCE_USAGE_NOT_PERMITTED`, no request |
| Database discarded (N14) | yes | yes (cluster, Redis, API process and worktree removed) |

**Cause.** The sandbox intercepts outbound TLS with its own certificate authority, which
`curl` trusts through its CA bundle setting. The HTTP harness verifies against certifi only and
ignores proxy and CA environment variables (ADR-028), so it refused the intercepted
certificate before any response. This is the intended behaviour; no code change follows.
Per the runbook, the run was not retried.

**Next attempt:** the owner runs [runbooks/openfootball.md](runbooks/openfootball.md) on a
machine with direct internet access, or the run waits for a deployed environment; the
evidence table is then completed in a docs-only PR.

## Validation results (task 03.8b)

Run locally on 2026-12-25 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17) and Redis. **No real request:** every test serves the
recorded fixtures through `httpx.MockTransport` (`text/plain; charset=utf-8`) with
pytest-socket on. The real excerpt was captured once by the orchestrator (N12; provenance in
`apps/api/tests/fixtures/ingestion/openfootball/PROVENANCE.md`). No sleeps; lists are
compared in an explicit order or as sets.

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 1225 passed (PostgreSQL and Redis tests required); total
  coverage 99%; `ingestion/openfootball.py`, `ingestion/providers.py`, `cli/ingest.py`,
  `ingestion/backfill.py` and `ingestion/http_client.py` 100%.
- The new and changed tests (`test_openfootball`, `test_http_client`,
  `test_import_boundaries`, `test_openfootball_sync`, `test_openfootball_backfill`) ran
  three times: 141 passed each time.
- Review fixes: upstream `et` (the score after extra time) is stored as extra-time goals
  (`et − ft`, ADR-008), and a kickoff in a DST gap is refused (`time_nonexistent`).
- `uv lock --check` and `uv audit --locked` (uv 0.14.0): clean; the lock adds only
  `tzdata` to the project's runtime dependencies (already locked at 2026.6).
- The API image builds (local Docker, uncommitted sandbox build context); inside it, with
  no network, `America/Sao_Paulo` resolves from `tzdata` 2026.6 and the User-Agent names
  the build commit.
- compose-smoke: not run; 03.8b changes no Compose file, smoke step or image layout.

| Check | Transport calls |
|---|---|
| Pinned backfill of `2025/br.1` | 1 |
| A second backfill at once (`--season-ref` or `--competition-ref`) | 0 (`FETCH_TOO_SOON`) |
| `--resume` of the done season | 0 (skipped) |
| `--dry-run`, `--file`, a season outside the registry, `--pin` on a fictional source | 0 (refused before any connection) |
| Unknown, pending or rejected source; CSV or fictional provider on the real source; openfootball provider on a synthetic source | 0 |
| A failed run (503), then retries 1 h and 23 h 59 min later | 1, 0, 0 (`FETCH_TOO_SOON`); 24 h later: 1 |
| 404, 429, 503, redirect, `text/html`, oversized body | exactly 1 each (no retry) |
| Paths outside the pinned prefix (`..`, encoded dot segments, another commit, another repo, `github.com`, `http`) | 0 |

## Validation results (task 03.8a)

Run locally on 2026-12-25 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17), Redis and Node 26. Fictional data only; no test opens a
socket to a non-local host, nothing real was fetched. No sleeps; lists are compared in an
explicit order or as sets; no assertion depends on the query plan.

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 1151 passed (PostgreSQL and Redis tests required); total
  coverage 99%; `cli/source.py` 97%, `ingestion/purge.py` 91%, `coverage/service.py` and
  `matches/schemas.py` 100%.
- The new and changed tests (`test_source_commands`, `test_staged_purge`,
  `test_withheld_results`, `test_migrations`, `test_source_cli`, `coverage/test_rules`)
  ran three times: 55 passed each time.
- Migration `13e1b805751d`: upgrade, downgrade to `17eccb739232` and upgrade again with
  30 purged records and a takedown row present (the purged records keep a NULL payload and
  are marked purged again); `alembic check` clean. The guards were exercised with raw SQL
  (SQLSTATE 23000): only the one-way purge changes the payload, and the checksum stays.
- `make openapi-check` and `make client-check`: up to date after regeneration (`Match`
  gains `result_state`; `status` is nullable). `pnpm lint`, `format:check`, `typecheck`
  and `test`: pass; `apps/web` does not render matches.
- compose-smoke (local Docker 29.9.3, uncommitted sandbox build override): all 52 checks
  passed; images built in 26 s, stack healthy in 19 s. New steps, on the synthetic demo
  source only:

| Step | Result | Time |
|---|---|---|
| source show | `approved/0` | <1 s |
| source register and review | `pending/approved/storage+display` | 3 s |
| source purge dry run | `true/16/null`; a second dry run purges the same records | 2 s |
| source takedown (season 2033) | `10/available -> 10/withdrawn`; `?status=finished` 0 items; no status or score | 1 s |
| source reinstate | `10/available`; `dataset_version` still 13 | 1 s |

The existing steps are unchanged (ingestion, backfill and `dataset_version` 13).

## Validation results (task 03.7b)

Run locally on 2026-12-25 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17) and Redis. No test opens a socket to a non-local host: the
fictional feed runs behind `httpx.ASGITransport` (through the `cli.ingest.http_transport`
seam or given to `backfill.backfill`), retry waits and spacing are configured to 0 s, and
lists are compared in an explicit order or as sets.

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 1139 passed (PostgreSQL and Redis tests required); total
  coverage 99%; `modules/ingestion/backfill.py`, `modules/ingestion/scheduled.py`,
  `cli/ingest.py`, `cli/admin.py` and `core/logging.py` 100%.
- The new and changed tests (`test_backfill`, `test_backfill_plan`, `test_ingest_cli`,
  `test_import_boundaries`, `test_scheduled_sync`, `test_ingest_commands`) ran three times:
  80 passed each time.
- `alembic check`: clean (no migration). OpenAPI export check: unchanged.
  `uv lock --check`: in sync. `uv audit`: no known vulnerabilities.
  `docker compose config --quiet`: valid; `fictional-feed` has no published port.
- gitleaks 8.30.1 (`make secrets-scan`): no leaks (the fictional key is `fictional-key`).
- compose-smoke (local Docker 29.9.3, with an uncommitted sandbox build override): all
  checks passed; stack healthy in 19 s with the `fictional-feed` profile. New steps:

| Step | Result | Time |
|---|---|---|
| backfill dry run | `true true 2032/synced/0/6,2033/synced/0/10` | 1 s |
| backfill over http | `http true 2032/synced/0/6,2033/synced/0/10`, 3 requests | 1 s |
| backfill resume | `1 2032/skipped/-/-,2033/skipped/-/-` (only the discovery request) | 1 s |
| backfill unauthorized | exit 1, `SOURCE_ERROR/SOURCE_UNAUTHORIZED/false/1`; no key or host printed | 1 s |
| backfill never publishes | `dataset_version` still 13 | <1 s |
| no secrets in logs | database password and feed keys absent from all service logs | <1 s |

The existing steps are unchanged (2032 and 2033 CSV syncs, `dataset_version` 13, the job
step `succeeded/1/succeeded/0/6/6` before the backfill).

## Validation results (task 03.7a)

Run locally on 2026-12-25 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17) and Redis. No test opens a socket to a non-local host
(`pytest-socket` stays on; `httpx.MockTransport` and `ASGITransport` only):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 1107 passed (PostgreSQL and Redis tests required); total
  coverage 99%; `modules/ingestion/http_client.py`, `modules/ingestion/fictional_http.py`,
  `seed/fictional_feed.py`, `workers/ingestion.py`, `core/logging.py` and
  `modules/ingestion/synthetic_csv.py` 100%.
- The new and changed tests (`test_http_client`, `test_fictional_http`,
  `test_fictional_feed`, `test_ingest_http_config`, `test_worker_ingestion`,
  `test_logging`, `test_import_boundaries`, `test_scheduled_sync`) ran three times: 183
  passed each time. Waits go through a fake clock and a seeded RNG; nothing sleeps.
- `alembic check`: clean (no migration). OpenAPI export check: unchanged.
  `uv lock --check`: in sync. `uv audit`: no known vulnerabilities.
- `uv.lock`: httpx moved from the dev group to the runtime dependencies, no version change
  (httpx 0.29.0, httpcore 1.0.9); uv 0.14.0 rewrote the lock header to `revision = 5`.
- API image built locally with `uv sync --locked --no-dev`: httpx 0.29.0 and httpcore
  1.0.9 import; the fictional feed answers `/healthz`, needs its key (401 without it) and
  refuses to start with `APP_ENV=production`.
- gitleaks 8.30.1 (`make secrets-scan`): no leaks.
- compose-smoke: not run; 03.7a changes no Compose file or smoke step (03.7b adds them).

## Validation results (task 03.6)

Run locally on 2026-12-25 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17) and Redis:

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 965 passed (PostgreSQL and Redis tests required); total
  coverage 99%; `core/jobs.py`, `modules/ingestion/feeds.py`, `modules/ingestion/scheduled.py`,
  `workers/db.py`, `workers/ingestion.py`, `workers/scheduler.py`, `cli/ingest_job.py` and
  `cli/ingest.py` 100%.
- The new integration tests (`test_job_run`, `test_scheduled_sync`, `test_worker_redis`,
  `test_migrations`) ran three times: 38 passed each time. They do not sleep: retries run
  through eager `apply`, the busy lock is held on a test connection.
- Migration `17eccb739232`: `alembic check` clean; the round trip with a `job_run` row
  present drops and recreates the table, its index and the guard.
- OpenAPI export check: unchanged.
- `scripts/compose-smoke.sh` (local sandbox override, not committed): all checks passed in
  1m52s, the five new steps included: no ingestion beat entry by default; a job on the
  worker `succeeded`, 1 attempt, 0 staged and 6 unchanged (about 1 s); `jobs[0]` in
  `ingest report` with `run.created_by` `worker:ingest-schedule`; `dataset_version` still
  13; an unknown source `dead` with `UNKNOWN_SOURCE` after 1 attempt (about 1 s), each with
  its log line.

## Validation results (task 03.5b)

Run locally on 2026-12-24 with Python 3.13 and uv 0.14.0, PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17) and Node 26:

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 860 of 861 passed (the Redis tests included); the OpenAPI path
  test failed until it listed the two new paths, then `tests/api` passed (114, with the new
  checks on the coverage and source schemas); total coverage 98.9%;
  `modules/coverage` 100% except `certification.py` 97% (the re-raise of an unmapped
  integrity error); the new provenance `queries`, `router` and `schemas` 100%.
- Migration `fe4cac80754b`: `alembic check` clean; the full upgrade, downgrade, upgrade
  round trip passes, and a round trip with a certification and a revocation present drops
  and recreates both tables.
- Certification: a stale checksum is `REPORT_STALE`; 2031 certifies (data version 6, one
  `source_coverage` row, 380/380) and reads `complete` without `NOT_CERTIFIED`, with the
  same checksum; a second run records nothing; two concurrent runs record one row; 2033 is
  `COVERAGE_NOT_CERTIFIABLE` (`SEASON_NOT_COMPLETED`, `FIXTURES_INCOMPLETE`,
  `SCORES_INCOMPLETE`); a rejected licence or a points deduction lapses it; revoke works on
  a lapsed certification and a second revoke is `NOT_CERTIFIED`; every update or delete of
  both tables and a snapshot of a `revoke` row fail with SQLSTATE 23000.
- API: `GET /api/v1/seasons/{id}/coverage` returns `{data, meta}` with no report checksum,
  ingestion block, actor or note; a source not approved for display is hidden;
  `GET /api/v1/sources` pages by slug with a bound cursor (`INVALID_CURSOR` 400, `limit`
  out of range 422).
- Statements: `season_coverage` runs 10 for 2031 and 10 for 2032 (one more than 03.5a, the
  latest certification row); `coverage show` 17 for 2033 and 17 for 2031 with one linked
  scope. Timing: 20 to 27 ms (warm) on the local cluster.
- `openapi.json` and the TypeScript client regenerated; `make openapi-check`,
  `make client-check` and `make lint-web` clean.
- `scripts/compose-smoke.sh` end to end (with an uncommitted local override for this
  sandbox's registry and TLS): every check passed in 2 min 8 s. New steps:
  `GET /api/v1/sources` through the web proxy lists `futverso-demo`; `certify 2031` pinned to
  the shown checksum records it and the API reads `complete/certified/0/12`, a second run is
  `already_certified` (3 s for both, mostly `docker compose exec`); `certify 2033` exits 1
  with `COVERAGE_NOT_CERTIFIABLE` and the API reads `partial/none/10/380/13`.

## Validation results (task 03.5a)

Run locally on 2026-12-24 with Python 3.13 and uv 0.14.0, and PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 840 passed, 3 skipped (the Redis tests); total coverage 99%;
  every file of `modules/coverage`, `ingestion/public.py` and `cli/coverage.py` 100%
  (`rules.py` 100% of lines and branches).
- `alembic check` on a freshly migrated database: no new operations.
- Generated round robins (circle method) for 4, 5, 20 and 24 clubs played 1, 2 and 3
  times pass with no reason; each mutation (missing, duplicated or swapped match, missing
  round, match without round, uncounted or cancelled score, unknown, zero or
  non-round-robin E, too few members, inactive member, cross-group or non-member match, duplicate leg,
  E not a multiple of the legs, shared E) gives exactly its reasons.
- Seeded seasons: 2031 `partial`, ready, reasons `[NOT_CERTIFIED]`, fixtures and scores
  380/380, data version 6; 2032 `partial`, ready, 552 + 2 fixtures and 554 scores (the
  awarded match counts), data version 12; 2033 `partial`, not ready, `SEASON_NOT_COMPLETED`,
  `FIXTURES_INCOMPLETE` and `SCORES_INCOMPLETE`, none blocking (0/380, then 10/380
  fixtures after the packaged feed). Rejecting the demo source's licence makes 2031
  `blocked` (`SOURCE_NOT_APPROVED`) with the same data version and a new checksum.
- The 2032 feed with only its season mapped: `ingest report` coverage is `blocked` by
  `OPEN_INGESTION_ERRORS`; before the season mapping, coverage is `[]`.
- Statements (SQLAlchemy `before_cursor_execute` listener): `season_coverage` runs 9 for
  2031 (380 matches) and 9 for 2032 (554), without linked scopes; `coverage show` runs 16
  for 2033 (10 matches) and 16 for 2031 (380), each with one linked scope.
- Timing: the 2032 report takes 23–25 ms (warm, three runs) on the local cluster.
- The new integration tests ran three times in a row, green each time (6 passed, about
  49 s per run).
- `openapi.json` and the TypeScript client are unchanged (no API change); no migration.
- `scripts/compose-smoke.sh` end to end (with an uncommitted local override for this
  sandbox's registry and TLS): every check passed in 1 min 39 s. New steps: coverage 2031
  `partial/true/NOT_CERTIFIED/380/380/380` (1.7 s, mostly `docker compose exec`); coverage
  2032 `.../554/554/554/552+2` (1.4 s); season 1999 exit 1 `UNKNOWN_SEASON`; the 2032
  `ingest report` coverage `[]`; the approval's `seasons[0].coverage.status` `partial`;
  coverage 2033 `partial/false/SEASON_NOT_COMPLETED,FIXTURES_INCOMPLETE,SCORES_INCOMPLETE,NOT_CERTIFIED/10/380/0`
  with no blocking reason (1.6 s); the 2033 `ingest report` `coverage[0].status` `partial`.

## Validation results (task 03.4b)

Run locally on 2026-12-24 with Python 3.13, uv 0.14.0, Node 26 and pnpm 12.30.1, and
PostgreSQL 16 (a throwaway cluster; CI runs PostgreSQL 17):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 795 passed, 3 skipped (the Redis tests); total coverage 99%;
  `matches/queries.py` and `matches/repository.py` 100%.
- `source_refs`: a match whose revisions cite two sources shows one entry per
  `(source, external_id)` at its latest version, sorted; a manual match shows `[]`;
  turning display off or rejecting the licence hides the source while the match stays;
  a ref never has a `version` above `revision.version`; the serialized JSON carries no
  payload, checksum, record id, licence note or terms URL.
- Statements per list request (SQLAlchemy `before_cursor_execute` listener): 5 for
  `limit=1` and 5 for `limit=100` (dataset version, page, clubs, revision links,
  displayable records).
- Seed: 12 releases, idempotent, counts unchanged except the 2033 season (20
  participations, 20 memberships, 38 rounds, `scheduled`, no matches); its structure
  check passes.
- The packaged 2033 feed through the CLI only: 10 staged and unresolved; season, stage
  and round mapped; 10 `new`; a dry run plans 10; the pinned approval publishes release 13
  (10 revisions, 10 mappings, 10 records, no structure issue); each match has one
  `futverso-demo` ref at version 1; a second approval is a no-op.
- `make openapi` and `make client` regenerated `openapi.json` and `schema.gen.ts`;
  `openapi-check` and `client-check` pass; `make lint-web` and `make test-web` pass
  (api-client 17 tests, web 67 tests).
- `scripts/compose-smoke.sh` end to end (with an uncommitted local override for this
  sandbox's registry and TLS): every check passed in 2 min 1 s. Of the eight new steps,
  the sync took 1 s, the three mappings 4 s and the approval 1 s; the other five are not
  timed by the script.
- No migration.

## Validation results (task 03.4a)

Run locally on 2026-12-24 with Python 3.13 and PostgreSQL 16 (a throwaway cluster; CI runs
PostgreSQL 17):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso`: 788 passed, 3 skipped (the Redis tests); total coverage 99%;
  `ingestion/publish.py` 99%.
- Fictional 30-match feed: one approval writes 1 release (`ingestion`), 30 matches,
  30 revisions with a source record, 1 outbox event, 30 confirmed match mappings (proposer
  and reviewer the actor), no other mapping, 30 records `published` at version 1. A second
  approval is a no-op. The update feed publishes 1 release with 3 revisions; `r07-m1`
  keeps its id at `current_version` 2.
- Interruptions injected after the release and after the mappings (a replaced service
  function, no sleeps): the next approval finishes with the same counts and the same
  `published_version`, `recovered: 30`.
- Stale plans: staged but unreconciled records, a mismatching `--expect-plan`, and an
  editor's release between derivation and publication each raise `PLAN_STALE` with no new
  release. The new integration tests passed three runs in a row.
- `--dry-run`: the row count of every table and the outbox are unchanged; the output
  carries a 64-hex plan checksum.
- Migration `31242df169d0`: round trip with 30 published records (downgrade to
  `reconciled`, upgrade), `alembic check` clean.
- A generated 552-row season (24 clubs, 46 rounds): first approval 3.7 s (3.3 s inside
  `publish_release`), the same as a dry run 3.8 s, a no-op 0.02 s.
- `openapi.json` and the TypeScript client are unchanged (no API change).

## Validation results (task 03.3b)

Run locally on 2026-12-24 with Python 3.13, uv 0.11.32 (the lockfile is unchanged) and
PostgreSQL 16 (a throwaway cluster; CI runs PostgreSQL 17):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso` with `TEST_DATABASE_URL`: 763 passed, 3 skipped (the Redis
  tests; CI runs them); total coverage 99%; `cli/admin.py` and `cli/ingest.py` 100%,
  `cli/common.py` 96%.
- The CLI-only demo flow (`test_the_demo_flow_uses_only_the_cli`): `ingest sync` stages
  30 records (30 `unresolved`); `ingest report` lists 24 unmapped keys (1 season,
  1 stage, 10 rounds, 6 clubs, 6 venues); one `map-* --confirm` per key; `ingest
  reconcile` gives 30 `new` and resolves 30 issues; the final report shows `{"new": 30}`
  and no open issue; a second sync stages 0 and finds 30 unchanged.
- Refused feed paths (absolute outside the root, `..`, a symlink out, missing, not
  `.csv`, a directory, an embedded NUL) exit 1 with `FILE_NOT_ALLOWED`, before any
  database connection, and nothing of the path appears on stdout or stderr.
- An injected `RuntimeError` exits 3 with `INTERNAL_ERROR`: no `Traceback`, no message,
  no URL; the audit line has `error_type: RuntimeError`. Invalid settings exit 3 with
  `SETTINGS_INVALID`.
- `--dry-run` sync: 30 staged and reconciled in the output, every table unchanged, and a
  later `ingest report` shows no run.
- `scripts/compose-smoke.sh` end to end (with an uncommitted local override for this
  sandbox's registry and TLS): every check passed in 1 min 41 s; the four new ingestion
  steps took about 8 s: `ingest sync` 6 staged and 6 unresolved, `ingest report` 6 open
  `UNRESOLVED_REFERENCES`, a second sync 0 staged and 6 unchanged, `/etc/hostname`
  refused with `FILE_NOT_ALLOWED` and not printed.
- `openapi.json` and the TypeScript client are unchanged (no API change); no migration.

## Validation results (task 03.3a)

Run locally on 2026-12-24 with Python 3.13, uv 0.14.0 and PostgreSQL 16 (a throwaway
cluster; CI runs PostgreSQL 17):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso` with `TEST_DATABASE_URL`: 740 passed, 3 skipped (the Redis
  tests; CI runs them); total coverage 99%; ingestion: `queries`, `repository`, `models`,
  `contract`, `errors`, `synthetic_csv` 100%, `reconciliation` 99%, `reconcile` 98%,
  `service` 95%.
- Migration `1410782612b5`: upgrade, `alembic check` (no drift), downgrade to
  `5c0e3d7a91b4` and upgrade again with 20 reconciled and 10 quarantined records present
  (`test_reconcile_migration.py`): the records return to `staged` and the verdicts go.
- The ingestion and migration integration tests passed in 3 consecutive runs (40 each).
- Timings (local), a generated 552-row season (24 clubs, 46 rounds): reconcile with no
  mappings 1.0 s (552 issues), the same again 0.35 s (nothing written), all mapped 1.4 s
  (552 `new`, 552 issues resolved), after publication 0.8 s (552 `unchanged`).
- `EXPLAIN`: the latest-in-scope page uses `ix_staging_record_latest`; held lookups use
  `ix_ingestion_issue_open_unlinked_ref`; linked issues use
  `ix_ingestion_issue_staging_record_id`.
- `openapi.json` and the TypeScript client are unchanged (no API change).

## Validation results (task 03.2)

Run locally on 2026-12-24 with uv 0.14.0 and PostgreSQL 16.15 (a throwaway UTF8 cluster;
CI is authoritative on 17).

| Check | Command | Result |
|---|---|---|
| Lint and format | `uv run ruff check .`, `uv run ruff format --check .` | clean |
| Types | `uv run pyright` | 0 errors |
| Unit | `uv run pytest tests/unit` | 385 passed |
| Integration | `uv run pytest tests/integration` | 217 passed, 3 skipped (Redis; CI runs them) |
| New test | `test_publish_gate.py::test_a_played_result_over_an_award_is_a_correction` | passed |
| OpenAPI | `make openapi-check` | up to date (no API change) |

No migration: the rule lives in `matches/rules.py` (`TRANSITIONS`), not in the database.

## Validation results (task 03.1)

Run locally on 2026-12-24 with Python 3.13, uv 0.14.0 and PostgreSQL 16.15 (a throwaway
cluster; CI runs PostgreSQL 17):

- `ruff check .`, `ruff format --check .`: clean. `pyright`: 0 errors.
- `pytest --cov=futverso` with `TEST_DATABASE_URL`: 712 passed, 3 skipped (the Redis
  tests; CI runs them); total coverage 98%; `futverso.modules.ingestion` 98% (contract,
  adapter, models, repository and errors 100%, service 95%).
- `alembic upgrade head`, `alembic check` (no drift), `downgrade 00ea59b095b0` and
  `upgrade head` again: clean; `test_upgrade_downgrade_upgrade_round_trip` covers it.
- The new ingestion integration tests passed in 3 consecutive runs.
- Timings (local): the 30-row fixture syncs in about 0.13 s; a generated 552-row file
  (24 clubs, double round robin) in 1.6 s fresh and 0.75 s on an identical reimport.
- `EXPLAIN` of the latest-staged lookup: `Index Scan using ix_staging_record_latest`.
- `openapi.json` and the TypeScript client are unchanged (no API change).

## Owner decisions in Stage 03

### 03.8c decisions (approved by the owner on 2026-12-26)

Recorded in [ADR-031](adr/ADR-031-openfootball-adapter.md) (amendment 03.8c) with the plan's
defaults. **Approved by the owner on 2026-12-26.**

13. **N13 When and where the first run happens:** after 03.8c merges, on a local Compose
    stack at `staging` HEAD (a dedicated Compose project), run by the orchestrator, on a
    database that is not shared. No deployed staging environment exists yet.
14. **N14 The run's database:** discarded after the evidence is recorded (`docker compose
    down --volumes`); only the documented counts and checksums are kept. No real payload
    reaches a shared database before 03.9.

### 03.8 decisions (approved by the owner on 2026-12-25)

Recorded in [ADR-030](adr/ADR-030-takedown-staged-purge-and-source-cli.md). **Approved by the
owner on 2026-12-25** with the recommended defaults; N2–N6 are implemented in 03.8a, and
N7–N12 in 03.8b ([ADR-031](adr/ADR-031-openfootball-adapter.md); season reference `2025/br.1`).

1. **N1 Publication of Série A 2025:** not in 03.8 (sync and reconcile only); the real
   catalog and publication move to 03.9.
2. **N2 Takedown scope:** the whole source, or one season (`--season C/L`).
3. **N3 Lifting a takedown:** append-only `withhold`/`reinstate` rows; the latest row per
   (source, season) wins. `source_takedown.season_id` has no foreign key.
4. **N4 API shape:** `result_state` (`available`/`withdrawn`); `status` nullable; scores
   null and `counted` false; `source_refs` omits the withheld source; withdrawn matches
   never match a `status` filter.
5. **N5 Coverage:** blocking `RESULTS_WITHHELD`; certification lapses.
6. **N6 CLI registration:** `source register` creates non-synthetic `pending` sources only.
7. **N7 Commit pin:** required `--pin SHA40` on `ingest backfill` for pinned providers.
8. **N8 Daily limit:** `FETCH_TOO_SOON` within 24 h of the scope's last run; one attempt.
9. **N9 Dry run with a live real source:** refused (`DRY_RUN_FETCH_REFUSED`).
10. **N10 Time zone:** IANA zone per competition code; `tzdata` at runtime.
11. **N11 User-Agent:** `futverso-ingestion/<sha or dev> (+https://github.com/sthefanoc/futverso)`.
12. **N12 Fixture origin:** a minimal real excerpt plus a hand-made fixture (fallback:
    hand-made only).

### 03.7 decisions (approved by the owner on 2026-12-25)

Implemented in 03.7a and 03.7b with the plan's recommended defaults and recorded in
[ADR-028](adr/ADR-028-http-provider-harness-and-backfill.md). **Approved by the owner on
2026-12-25**; D8, D9, D11 (Compose service) and D13 are implemented in 03.7b.

1. **D1 Split:** 03.7a harness; 03.7b backfill, Compose feed service and smoke steps.
2. **D2 httpx at runtime:** moved from the dev group to the project dependencies (lock
   stays at 0.29.0).
3. **D3 Pre-G1 host rule:** `.example` hosts only, the base URL host listed, no userinfo,
   query or fragment; `https`, or `http` only in `local`/`test`.
4. **D4 In-process retries:** 3 attempts, full jitter capped at 30 s; 408, 429, 5xx,
   timeouts and transport errors only; `Retry-After` honoured up to the cap, a longer one
   raised with `retry_after_s`.
5. **D5 `Retry-After` in the job countdown:** `min(600, max(backoff, ceil(retry_after_s)))`
   (ADR-027 amendment).
6. **D6 Spacing and budget:** 1.0 s between requests and 500 requests per provider
   instance; a shared daily quota is debt.
7. **D7 No ETag** in 03.7 (debt).
8. **D8** `ingest backfill` as an admin CLI subcommand (03.7b).
9. **D9** Backfill resume from the latest `ingestion_run` of each season scope (03.7b).
10. **D10 No scheduled HTTP scopes:** the worker stays CSV-only.
11. **D11 Fictional feed** in `futverso/seed/fictional_feed.py`, `local`/`test` only; its
    Compose service in 03.7b.
12. **D12 ADR-028,** amending ADR-027 and ADR-022 (ADR-021 in 03.7b).
13. **D13** Backfill with `--http` or `--file` (03.7b).
14. **D14 Strictly sequential:** one request in flight per provider.

### 03.6 decisions (approved by the owner on 2026-12-25)

Implemented in 03.6 with the plan's recommended defaults and recorded in
[ADR-027](adr/ADR-027-scheduled-ingestion-jobs.md). The owner approved them on 2026-12-25:

1. **Dead letter** in a generic `job_run` table in `core` (no foreign keys), not only in
   `ingestion_run` and the logs.
2. **Retry policy:** `INGEST_SYNC_MAX_RETRIES=3` (4 attempts), backoff
   `min(600, 30·2^(n-1))` s, no jitter.
3. **Only transient failures retry** (retryable provider errors, database or network
   unavailable, the soft time limit); every other error is `dead` at once, an unexpected
   one as `INTERNAL_ERROR`.
4. **A busy scope lock is `skipped`** (`RUN_IN_PROGRESS`), not retried.
5. **One fixed interval** (`INGEST_SYNC_INTERVAL_SECONDS`, 900 s, 60 to 86400) and the
   schedule off by default everywhere; enabling it needs scopes.
6. **The smoke test triggers the job** through the broker and checks that beat has no
   ingestion entry by default.
7. **Reconcile after every successful sync.** The optional `INGEST_SYNC_RECONCILE` switch
   was left out (size budget).
8. **ADR-027 plus an ADR-005 amendment.**
9. **A separate trigger,** `python -m futverso.cli.ingest_job`, outside the admin CLI.
10. **Scheduler actor `worker:ingest-schedule`,** overridable with `ingest_job --actor`.

### 03.5 decisions (approved by the owner on 2026-12-24)

Implemented in 03.5a and recorded in
[ADR-026](adr/ADR-026-coverage-quality-and-edition-certification.md). The owner also kept
`ROUND_COUNT_MISMATCH` as blocking (strict criteria):

1. **Split 03.5** into 03.5a (coverage on read, checks, CLI) and 03.5b (certification,
   public endpoints, client).
2. **Coverage computed on read**; `source_coverage` written only as a snapshot at
   certification (03.5b).
3. **Manual `coverage certify`** that lapses when the data version changes, plus
   `coverage revoke` (03.5b).
4. **Three statuses** (`complete` only when certified, `partial`, `blocked`), with
   `NOT_CERTIFIED` and `ready_for_certification`.
5. **Strict criteria, no waivers.**
6. **Multiplicity derived from `scheduled_games_expected`**, no ruleset schema v2.
7. **Public exposure** limited to display-approved sources, with minimal fields (03.5b).

All approved by the owner on 2026-12-24 (the G1 licence gate itself stays an owner
decision before 03.8; these are its agreed starting rules).

1. **Stage 03 split** (above): 03.1 ends at staging; `source_refs` and revision-level
   idempotency in 03.4. Also accepted: the 03.1 diff of about 2,890 hand-written lines.
2. **Match mappings created by ingestion (03.4).** A match that ingestion creates
   gets its external mapping confirmed with the ingestion actor as proposer and reviewer
   (identity creation, not a fuzzy match); club, season, stage, round and venue mappings
   always need a reviewed `map-*` step.
3. **Licence gate G1 starting rules (before 03.8).** Evaluate free datasets with an explicit
   licence first and contract no paid API without an approved budget; takedown purges
   payloads (raw and staged) and hides affected revisions from public reads, never
   deleting revisions; without rights the product stays private or synthetic.
4. **Async ingestion in Celery (03.6).** One `asyncio.run()` per task
   invocation, recorded as an ADR-005 amendment.

### 03.4 decisions (approved by the owner on 2026-12-24)

Decisions 1–3 were implemented in 03.4a (ADR-024); decisions 4–6 in 03.4b (ADR-025):

1. **Split 03.4** into 03.4a (service, command, state) and 03.4b (`source_refs`, OpenAPI
   and client, 2033 demo season, compose smoke).
2. **`PLAN_STALE` refuses the whole batch**: nothing is published from a stale plan.
3. **The `--actor` handle** is the proposer and reviewer of auto-confirmed match mappings.
4. **Refs come from published revisions**, never from mappings or staging.
5. **`external_id` and `reference_uri`** are exposed for display-approved sources.
6. **A structure-only demo season 2033** plus a packaged feed that fills it through
   `ingest approve`.

### 03.3 decisions (approved by the owner on 2026-12-24)

Implemented in 03.3a and recorded in ADR-023:

1. **Split 03.3** into 03.3a (the engine) and 03.3b (CLI, `map-*`, traceback debt).
2. **Scoped mapping keys** for seasons, stages and rounds
   (`competition/season[/stage[/round]]`, `%` and `/` escaped); clubs, venues and matches
   keep the raw reference.
3. **`map-match` in 03.3b**: an existing unmapped match is never attached automatically.
4. **A missing `stage_ref` goes to quarantine.**

## Next recommended task

**A successful first openfootball run.** Attempt 1 (2026-12-26) failed in the agent
sandbox because of TLS interception (evidence above). The next attempt needs a machine with
direct internet access (the owner, following [runbooks/openfootball.md](runbooks/openfootball.md))
or a deployed environment; its evidence goes in a docs-only PR, and then **03.8 is
completed**. Next, **03.9**: the real edition catalog import, mappings, approval and
certification (Premier League 2024/25 and 2025/26 or Série A 2026, per ADR-029 D4), with the raw
retention job and the scheduled HTTP scopes.

### Previous recommendation (task 03.8b)

**03.8c**: the Compose HTTP defaults fix, the D9 attribution in coverage, the openfootball
runbook and the smoke steps. After it merges the orchestrator makes the first manual run of
`2025/br.1.json` (stage and reconcile only, N1).

### Previous recommendation (task 03.8a)

**03.8a**: the staged-payload purge, the source takedown and the `source` CLI
([ADR-030](adr/ADR-030-takedown-staged-purge-and-source-cli.md)). After it merges,
**03.8b**: the openfootball `football.json` provider on the 03.7 harness, with a pinned
commit, the daily fetch limit and the synthetic-only guard lifted by ADR amendment
(ADR-031), tested with fixtures only. Then **03.8c**: the Compose HTTP defaults fix,
attribution in coverage, the runbook and the first manual run.

### Previous recommendation (gate G1)

**03.8, pending G1 approval** ([ADR-029](adr/ADR-029-g1-licence-gate-and-first-sources.md),
decisions D1–D11). 03.8 starts with its prerequisites:

- the staged-payload purge;
- the takedown suppression of public reads;
- `source register`, `source review` and `source purge`.

It then writes the openfootball `football.json` adapter on the 03.7 harness, amends ADR-022
(the synthetic-only guard) and ADR-028 (the host rule), and fixes the Compose HTTP defaults
debt. **Fallback:** if the owner rejects D1 or keeps the product synthetic, **03.10** closes
Stage 03.

### Previous recommendation (task 03.7b)

**G1 licence gate (owner decision)**, before 03.8: which real sources, the terms review of
each, the takedown procedure, the staged-payload purge, what the product shows without
rights, and the budget for any paid API. With G1 approved, **03.8** writes the first real
adapter on the 03.7 harness and lifts the synthetic-only guard by ADR amendment; if G1
keeps the product synthetic, **03.10** closes Stage 03.

### Previous recommendation (task 03.7a)

**03.7b ingestion backfill** after 03.7a: `ingest backfill` over the HTTP harness or a CSV
feed (discovery, `--resume`, `--limit`, `--max-pages`, `--dry-run`), the public
`ensure_ingestible` check before any request, the Compose `fictional-feed` service and the
smoke steps. After 03.7b: G1 (owner), then 03.8, or 03.10 if G1 keeps the product
synthetic.

### Previous recommendation (task 03.6)

**03.7 HTTP provider harness**: an HTTP `FootballProvider` against a fictional `.example`
provider with timeouts, retries with jitter and `Retry-After`, its retryable errors fed to
the 03.6 job classification, and a `backfill` CLI with `--dry-run` and `--resume`.

### Previous recommendation (task 03.5b)

**03.6 scheduled ingestion**: a Celery sync task for the synthetic provider with one
`asyncio.run()` per invocation (ADR-005 amendment), finite retries and a dead letter, a
worker database session and `depends_on: migrate`, beat windows off by default.

### Previous recommendation (task 03.5a)

**03.5b certification and public coverage**: `coverage certify` and `coverage revoke` with
a `source_coverage` snapshot that lapses with the data version, `GET /seasons/{id}/coverage`
and `GET /sources` for display-approved sources, the OpenAPI document and the client.

### Previous recommendation (task 03.4b)

**03.5 coverage and quality**: `source_coverage`, fixture counts and pairs per edition,
certified, partial and blocked editions, `GET /seasons/{id}/coverage` and `GET /sources`.

### Previous recommendation (task 03.4a)

**03.4b source references**: `source_refs` on the match API (OpenAPI and client), the
2033 demo season published through `ingest approve`, and the compose-smoke approval steps.

### Previous recommendation (task 03.3b)

**03.4 publication**: `ingest approve` publishes the reconciled `new` and `changed`
records through `publish_release(cause=ingestion)`, each change naming its source record,
with auto-confirmed match mappings for created matches, zero duplicate revisions on
reimport, `source_refs` on the match API and the structure check after an imported season.

### Previous recommendation (task 03.3a)

**03.3b admin CLI for ingestion**: `ingest sync`, `report`, `reconcile` and `resolve`,
the `map-*` mapping commands (including `map-match`), and the CLI traceback debt.

### Previous recommendation (task 03.1)

**03.3 reconciliation and quarantine** on the staged records of 03.1: resolve references
only through confirmed `external_mapping` rows, quarantine the rest with issues, treat an
open error issue (such as a conflicting duplicate) as blocking, and add the admin CLI
`ingest sync` and `ingest report`.

### Previous recommendation (Stage 02 closure)

**03.1 Ingestion foundation on synthetic data**: the `FootballProvider` protocol and DTOs,
the `ingestion_run`/`staging_record`/`ingestion_issue` schema, and a CSV adapter driven by
fictional `.example` fixtures. Reimporting the same file produces zero new revisions, and
unmapped external ids go to quarantine through `external_mapping`. It needs no licence
and prepares the licence gate. Short follow-ups in Stage 03: `awarded → finished` as
correction-only (owner-approved), `source_refs` on the match resource with the first task
that publishes ingested records, and running the structure check after each imported
season.
