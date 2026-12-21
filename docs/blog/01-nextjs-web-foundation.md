---
title: "A web front door that tells the truth: Next.js, a generated client and a same-origin API proxy"
slug: nextjs-web-foundation
date: 2026-12-21
tags: [nextjs, react, typescript, openapi, pnpm, playwright, accessibility, security]
summary: "How Futverso added its first web page: a pnpm workspace on Node 26 with a 7-day release cooldown, a TypeScript client generated from the committed OpenAPI contract, a Next.js Route Handler that proxies a small allowlist of API paths with Problem Details errors, and tests that check the page in three API states, with axe, on desktop and mobile."
status: draft
---

# A web front door that tells the truth

## Context

Futverso is a Brazilian football analytics, simulation and games platform built as a
modular monolith: a FastAPI API on PostgreSQL, with a committed OpenAPI contract
(`apps/api/openapi.json`) and a Docker Compose stack from the previous tasks. Stage 01 also
asks for a web app and a TypeScript client generated from that contract.

Task 01.4 was split in two. This article covers 01.4a: the workspace, the client, the
Next.js app, tests, Make targets and CI. Packaging the web app as a container and adding it
to Compose is 01.4b.

## Problem

There is no football data yet, so the first page cannot show any. What it can do is be
honest: say what Futverso will be, say that it is under construction, and show whether the
API it depends on is actually working. That turns the page into a useful end-to-end check
of the whole chain (browser, web server, API, database) instead of a placeholder.

Constraints:

- The browser should only talk to its own origin (no CORS, no API address in client code).
- The API address must be runtime configuration, because 01.4b builds one image that runs
  in several environments.
- Types must come from the contract, and drift must fail CI.
- pt-BR UI, WCAG 2.2 AA, and security headers from day one.
- Reproducible installs, and no freshly published package versions.

## Alternatives considered

**Calling the API directly from the browser.** Simple, but it needs CORS on the API and
puts the API's public address in the client bundle. Rejected.

**Next.js `rewrites()`.** The usual answer for a same-origin proxy. We tested it: a build
with `API_INTERNAL_URL=http://127.0.0.1:8000`, started with
`API_INTERNAL_URL=http://127.0.0.1:18099` (nothing listening there), still sent
`/rw/health/ready` to port 8000 and got `200 {"status":"ready"}`. The destination was in
`.next/routes-manifest.json` as `127.0.0.1:8000`. Rewrites are resolved at build time, so
an image would be tied to one API address. Rejected.

**A Route Handler proxy.** A catch-all `app/api/[...path]/route.ts` that reads
`API_INTERNAL_URL` on every request. More code, but every rule is explicit and unit
tested. Chosen.

**Hand-written types vs generated.** Hand-written types drift silently. openapi-typescript
generates types from the contract; openapi-fetch gives a typed `GET('/health/ready')`
without code generation for each endpoint. Chosen.

## Implementation

### Workspace and supply chain

A pnpm 12.30.1 workspace at the repository root holds `apps/web` and
`packages/api-client`. The pnpm version is pinned in `packageManager` with its SHA-512,
and `engineStrict` makes pnpm refuse any Node major other than 26 (`.nvmrc`). Node 26 no
longer bundles Corepack, so pnpm is installed with npm.

`pnpm-workspace.yaml` sets `minimumReleaseAge: 10080`: pnpm will not resolve any version
published less than seven days ago. That one setting decided several versions. For
example, the newest Next.js 16 release allowed was 16.5.1, and Playwright 1.66.0. Every
`package.json` uses exact versions. No dependency needed an install script.

Some majors are held back on purpose: TypeScript stays on 5.9.3 because the TypeScript
ESLint peer range in `eslint-config-next` excludes 6 and 7. ESLint stays on 9 because the
Next.js plugins do not support 10 yet. Dependabot ignores those majors, but not Next.js or
React majors.

### The generated client

`packages/api-client/scripts/generate.mjs` runs openapi-typescript on
`apps/api/openapi.json` and writes `src/schema.gen.ts` with a header that records the
contract's SHA-256. `make client-check` regenerates in memory and fails if the committed
file differs, so an API change without `make client` fails CI.

### The proxy

The Route Handler forwards only two path families: `/api/v1/*` (unchanged, `GET` only,
because the API's routes there are GET-only) and `/api/health/live|ready` (mapped to
`/health/*`, `GET` and `HEAD`). Everything else is a Problem Details response:

| Situation | Status | `code` |
|---|---|---|
| Other method, or `HEAD` outside the health probes | 405 | `METHOD_NOT_ALLOWED` |
| Unknown path, dot segments, encoded `/` or `\` | 404 | `NOT_FOUND` |
| API unreachable | 502 | `UPSTREAM_UNAVAILABLE` |
| Upstream redirect, non-JSON body, or body over 1 MiB | 502 | `UPSTREAM_UNAVAILABLE` |
| Headers and body not complete within 5 s | 504 | `UPSTREAM_TIMEOUT` |
| `API_INTERNAL_URL` missing or invalid in production | 500 | `PROXY_MISCONFIGURED` |

The body is buffered under the same deadline before anything is sent. An earlier
version only timed the headers, so a slow body could reach the browser as a truncated
`200`. Only JSON content types are relayed, and every `/api/*` response carries
`Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; sandbox` plus
`nosniff`. Without that, an upstream `text/html` response would run as a page on the web
origin, under the page CSP that allows inline scripts. An independent review found both
issues.

Headers are allowlisted in both directions, so cookies and other request headers are not
forwarded and upstream response headers are dropped unless listed. An incoming
`x-request-id` is kept only if it matches `^[A-Za-z0-9._-]{1,128}$`; otherwise the proxy
generates one, and the same ID appears in the error body. The configured URL must be a
plain `http`/`https` origin and is never logged.

### The page

The page is a Server Component in pt-BR with one client island: the status widget. It
uses TanStack Query with automatic retries and refetch on focus turned off, so the user
sees a failure immediately and decides when to retry. It has three states:

- **API disponível:** readiness returned 200.
- **API no ar, mas o banco de dados não respondeu:** readiness returned 503.
- **Não foi possível contatar a API:** anything else, with the reference code (request ID)
  when there is one.

Each state shows the check time in Brasília time. The non-ready states have a
"Tentar novamente" button that is disabled and marked `aria-busy` while checking. The
result is announced through a polite live region.

![The API status widget in the ready state](assets/01-nextjs-web-foundation-status.png)

`next.config.ts` sends a Content-Security-Policy, `nosniff`, `Referrer-Policy`,
`X-Frame-Options: DENY` and `Permissions-Policy` on every path, and removes
`X-Powered-By`.

### Make and CI

Make targets are split into `-api` and `-web` variants with aggregates (`make setup`,
`make lint`, `make test`, `make format`, `make audit` do both). The workflow is now called
"CI" and has two new jobs, both required by the `ci-ok` aggregator:

- `web`: client check, lint, unit tests, build and audit.
- `web-e2e`: Playwright against the production build.

New actions are pinned by commit SHA.

## Tests and results

All numbers below are from real runs on 2026-12-21 (Node 26.15.1, pnpm 12.30.1).

| Check | Result |
|---|---|
| Unit tests (`make test-web`) | 11 (api-client) + 67 (web) passed |
| Web coverage (`lib/`, `features/`) | 100% lines, 98.33% branches (threshold 80%) |
| Lint (`make lint-web`) | ESLint 0 errors / 0 warnings, Prettier clean, `tsc` clean |
| Build | `○ /` static, `ƒ /api/[...path]` dynamic |
| Playwright (`make e2e-web`, no retries) | 18 passed in 6.4 s (9 tests on 1280×800 and 360×740) |
| axe (WCAG 2.0/2.1/2.2 A and AA tags) | 0 violations on desktop and mobile |
| `pnpm audit` (runtime and dev) | No known vulnerabilities |

The end-to-end tests run against a small stub API whose state can be switched between
ready, not ready and down. They check each widget state, the retry flow, the skip link,
that there is no horizontal overflow on a 360 px screen, the security headers and the
proxy's 404 and 405 answers. They also check that an HTML response from the stub API
becomes a 502, that `/api/*` responses carry the sandbox CSP, and that `HEAD` works only on
the health probes.

We also ran the page against the real Compose stack:

- Stopping PostgreSQL made `/api/health/ready` return 503 and the page show "API no ar,
  mas o banco de dados não respondeu". After starting it again, "Tentar novamente" went
  back to "API disponível".
- Stopping the API container gave a 502 `UPSTREAM_UNAVAILABLE` Problem Details and the
  "Não foi possível contatar a API" state with a reference code. Retry recovered after the
  restart.
- `/api/v1/version` through the proxy returned the commit the image was built from.

## Trade-offs and limitations

- The CSP allows `'unsafe-inline'` scripts because Next.js injects inline bootstrap
  scripts. A nonce-based policy needs every page rendered dynamically. Recorded as debt.
- The proxy only supports reads. Writes will need CSRF protection and body limits.
- The 7-day cooldown also delays urgent security releases; those need an explicit
  exception.
- `.nvmrc` pins only the Node major, so patch versions can differ between machines and CI.
- CI downloads Chromium on every end-to-end run.
- The web app is not in Compose yet (01.4b).

## Lessons learned

- Test framework assumptions directly. Building with one address and running with another
  showed in a minute that rewrites are fixed at build time.
- A release cooldown pins versions as much as a lockfile does: it decided which Next.js,
  Playwright and Vite versions we got.
- A page that shows real system state is a better first page than a placeholder. It turned
  out to be an end-to-end test for the whole stack.

## Next steps

Task 01.4b: a non-root web image and a `web` service in Compose that reaches the API at
`http://api:8000`, with a smoke check in CI. Then 01.5: Celery and the end of Stage 01.
