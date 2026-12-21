# ADR-002: Monorepo, modular monolith and a single PostgreSQL database

- Status: Accepted
- Date: 2026-12-20

## Context

The product spans catalog, matches, ingestion, standings, analytics, simulations,
predictions, identity, games, intelligence and fantasy. These areas share entities and
need consistent transactions (for example publishing a corrected match and recomputing
snapshots). A small team benefits from one deployable backend and atomic cross-cutting
changes; microservices are explicitly out of the MVP.

## Decision

- One Git repository holds the API (`apps/api`), the web app (`apps/web`, task 01.4),
  generated packages (`packages/api-client`) and documentation.
- The backend is a modular monolith: modules under `src/futverso/modules/<domain>/` will
  communicate through public services and DTOs, never through another module's repository
  or tables. `core/` holds infrastructure only and must not import modules.
- PostgreSQL is the single canonical store. SQLite is not used anywhere, including tests;
  integration tests run against real PostgreSQL. Caches are disposable.
- Heavy processes (ingestion, long simulations) run in separate worker processes (Celery,
  task 01.5) that share the codebase and database.

## Consequences

- Simple transactions and releases; one migration history.
- Module boundaries are enforced by convention and review now; an import-linter style check
  can be added once modules exist.
- Scaling is vertical plus worker processes until measurements justify more.
- Stage 01 creates no `modules/` or `workers/` package; they appear when first needed.

## References

- [docs/00-architecture.md §2 (ADR-002), §3, §4](../00-architecture.md)
