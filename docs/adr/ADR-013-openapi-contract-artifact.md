# ADR-013: OpenAPI contract as a committed, deterministic artifact

- Status: Accepted
- Date: 2026-12-20

## Context

The web app consumes a TypeScript client generated from the API's OpenAPI document
(00 §5, task 01.4), and CI must detect contract changes (task 01.2). Generating the client
from a running server couples frontend builds to a live backend and a database; generating
it from a file requires the file to be reproducible byte for byte.

## Decision

- The OpenAPI document is committed at `apps/api/openapi.json`.
- It is produced by `python -m futverso.cli.openapi export` (`make openapi`), which builds
  the app from fixed placeholder settings: no environment variables, no database and no
  lifespan.
- Serialization is `json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False)` plus a
  trailing newline. `info.version` is the package version; the git commit is never included.
- `--check` (`make openapi-check`) exits 1 when the committed file differs. CI runs it from
  task 01.2; task 01.4 generates `packages/api-client` from this file.
- Problem Details responses are declared under `application/problem+json`, and the
  `ProblemDetails` schema is published in `components.schemas`.

## Consequences

- Every API change shows up as a reviewable diff of `openapi.json` in the PR.
- Contributors must run `make openapi` after changing routes or models; CI enforces it.
- Breaking changes require an ADR and a new API version (00 §5).

## References

- [docs/00-architecture.md §5](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), implementation steps 4 and 6
