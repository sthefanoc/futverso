# Architecture decision records

Each ADR records one decision: its context, the decision itself, and its consequences.
ADRs are immutable once accepted; a change of direction is a new ADR that supersedes the
old one.

The baseline decisions were first listed in
[docs/00-architecture.md §2](../00-architecture.md#2-decisões-arquiteturais-adrs). They are
formalized here when the stage that depends on them starts. Formalizing an ADR does not
change the decision recorded in §2.

## Format

`Title`, `Status` (Proposed, Accepted, Superseded by ADR-NNN, Deprecated), `Date`,
`Context`, `Decision`, `Consequences`, `References`.

## Index

| ID | Title | Status |
|---|---|---|
| [ADR-001](ADR-001-fastapi-backend.md) | FastAPI as the only backend HTTP framework | Accepted |
| [ADR-002](ADR-002-modular-monolith-monorepo-postgresql.md) | Monorepo, modular monolith and a single PostgreSQL database | Accepted |
| [ADR-003](ADR-003-sqlalchemy-async-psycopg-alembic-pydantic.md) | SQLAlchemy 2 async, psycopg 3, Alembic and Pydantic 2 | Accepted |
| [ADR-004](ADR-004-nextjs-react-typescript-frontend.md) | Next.js App Router, React and TypeScript for the web app | Accepted |
| [ADR-005](ADR-005-redis-celery-jobs-single-beat.md) | Redis as broker, Celery for background jobs, a single beat | Accepted (amended by 03.6) |
| [ADR-006](ADR-006-own-ids-and-source-adapters.md) | Own identifiers, curated slugs and source adapters | Accepted |
| [ADR-007](ADR-007-versioned-immutable-rulesets.md) | Versioned, immutable rulesets validated against a schema | Accepted |
| [ADR-008](ADR-008-immutable-match-revisions-and-dataset-releases.md) | Immutable match revisions and dataset releases | Accepted |
| ADR-009 to ADR-010 | Read-only AI tools; anonymous-first MVP | In 00 §2; formalized when their stages start |
| [ADR-011](ADR-011-reproducible-builds-and-runtime-versions.md) | Reproducible builds, lockfiles and documented runtime versions | Accepted |
| ADR-012 | No mandatory ML provider dependency | In 00 §2; formalized in Stage 07/09 |
| [ADR-013](ADR-013-openapi-contract-artifact.md) | OpenAPI contract as a committed, deterministic artifact | Accepted |
| [ADR-014](ADR-014-ci-pipeline-github-actions.md) | CI pipeline on GitHub Actions | Accepted |
| [ADR-015](ADR-015-container-images-and-local-stack.md) | Container images and the Docker Compose local stack | Accepted (03.8c note: Compose HTTP defaults) |
| [ADR-016](ADR-016-list-pagination-contract.md) | List pagination contract (keyset cursors) | Accepted |
| [ADR-017](ADR-017-competition-structure.md) | Competition structure: stages, groups, participations and rounds | Accepted |
| [ADR-018](ADR-018-source-provenance-and-licence-gate.md) | Source provenance and the licence gate | Accepted (amended by 03.8a) |
| [ADR-019](ADR-019-point-adjustments.md) | Point adjustments as an immutable lineage in dataset releases | Accepted |
| [ADR-020](ADR-020-transactional-outbox.md) | Transactional outbox in `core` (relay deferred) | Accepted |
| [ADR-021](ADR-021-admin-cli-and-demo-seed.md) | Admin CLI and the synthetic demo seed | Accepted (amended by 03.3b, 03.7b, 03.8a and 03.8b) |
| [ADR-022](ADR-022-ingestion-contract-runs-and-staging.md) | Ingestion contract, runs and staging | Accepted (amended by 03.7a, 03.7b and 03.8b) |
| [ADR-023](ADR-023-reconciliation-and-quarantine.md) | Reconciliation and quarantine | Accepted (amended by 03.4a) |
| [ADR-024](ADR-024-publication-of-ingested-records.md) | Publication of ingested records | Accepted |
| [ADR-025](ADR-025-source-references-on-the-match-resource.md) | Source references on the match resource | Accepted (amended by 03.8a) |
| [ADR-026](ADR-026-coverage-quality-and-edition-certification.md) | Coverage, quality checks and edition certification | Accepted (amended by 03.8a and 03.8c) |
| [ADR-027](ADR-027-scheduled-ingestion-jobs.md) | Scheduled ingestion jobs: `job_run`, finite retries and the dead letter | Accepted (amended by 03.7a and 03.8b) |
| [ADR-028](ADR-028-http-provider-harness-and-backfill.md) | HTTP provider harness and the backfill command | Accepted (D3 amended by 03.8b) |
| [ADR-029](ADR-029-g1-licence-gate-and-first-sources.md) | G1 licence gate and the first real sources | Accepted |
| [ADR-030](ADR-030-takedown-staged-purge-and-source-cli.md) | Source takedown, staged-payload purge and the source CLI | Accepted |
| [ADR-031](ADR-031-openfootball-adapter.md) | openfootball adapter: pinned host, guard and daily limit | Accepted (amended by 03.8c: first run procedure; N13 and N14 approved by the owner on 2026-12-26) |
