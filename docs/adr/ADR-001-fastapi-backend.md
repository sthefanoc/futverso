# ADR-001: FastAPI as the only backend HTTP framework

- Status: Accepted
- Date: 2026-12-20

## Context

Futverso needs an HTTP API that serves public read models (standings, comparisons,
simulations), later authenticated features (games, fantasy) and an AI tool layer. The API
contract is consumed by a generated TypeScript client, so it must be described precisely by
OpenAPI. The project is also a portfolio for typed Python, explicit contracts and ML
integration. Django/DRF was the familiar alternative: it ships an admin, auth and an ORM,
but its ORM is synchronous-first and its OpenAPI story relies on extra packages.

## Decision

- FastAPI is the only backend HTTP framework. Django is not introduced, not even for an
  admin.
- The app is built by a factory, `futverso.main.create_app(settings: Settings | None)`, with
  a lifespan that owns process-wide resources (the database engine today).
- All versioned endpoints hang off `api_v1_router` (`/api/v1`). Operational probes
  (`/health/live`, `/health/ready`) are mounted at the root.
- Errors use RFC 9457 Problem Details (`application/problem+json`) with `code` and
  `request_id` extensions, produced by central exception handlers.
- Cross-cutting HTTP concerns (request IDs, access logs) are pure ASGI middleware.

## Consequences

- Pydantic models give typed request/response contracts and a generated OpenAPI document.
- Admin, accounts, sessions and permissions must be built explicitly (planned for Stage 08;
  admin through a protected API/CLI as stated in 00 §7).
- The domain layer must not import FastAPI; only `api/` and `core/` infrastructure do.

## References

- [docs/00-architecture.md §2 (ADR-001), §5](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), implementation step 2
