# ADR-004: Next.js App Router, React and TypeScript for the web app

- Status: Accepted
- Date: 2026-12-21

## Context

[docs/00-architecture.md §2](../00-architecture.md) lists ADR-004 as "Next.js App Router,
React/TypeScript, TanStack Query, ECharts, Tailwind, shadcn/ui". Stage 01 (docs/01-setup.md,
steps 1, 3 and 5) asks for a web app in `apps/web`, a TypeScript client generated from the
committed OpenAPI contract in `packages/api-client` ([ADR-013](ADR-013-openapi-contract-artifact.md)),
web checks in CI and, later, a `web` service in Compose.

Task 01.4 was split by the orchestrator (owner may override):

- **01.4a** (this ADR): workspace, generated client, the Next.js app with an API status
  page, unit and end-to-end tests, Make targets, CI jobs and Dependabot.
- **01.4b**: the web container image and the `web` service in `compose.yaml`.

## Decision

- **Framework:** Next.js 16 App Router with React 19 and TypeScript (strict, plus
  `noUncheckedIndexedAccess`). Server Components by default; client components only where
  state is needed (the API status widget and the TanStack Query provider).
- **Data fetching:** TanStack Query 5 in the browser. The readiness query disables automatic
  retries and refetch on focus, so failures are shown immediately and retried only when
  the user asks.
- **API client:** `@futverso/api-client` (pnpm workspace package) generated with
  openapi-typescript from `apps/api/openapi.json`, wrapped by openapi-fetch. The generated
  file is committed with the contract's SHA-256 in its header; `make client-check` fails on
  drift and runs in CI.
- **Browser to API:** the browser calls only its own origin. A Route Handler
  (`app/api/[...path]/route.ts`) proxies `GET` for `/api/v1/*` and `GET`/`HEAD` for
  `/api/health/{live,ready}` to `API_INTERNAL_URL`, which is read **at request time**. It
  forwards an allowlist of headers and validates `x-request-id`. It buffers the upstream
  body (1 MiB cap) under a single 5 s deadline and relays only JSON content types. Every
  `/api/*` response gets a sandboxing CSP (`default-src 'none'; frame-ancestors 'none';
  sandbox`) and `nosniff`. Failures are RFC 9457 Problem Details: 502 unreachable,
  redirect, non-JSON or oversized; 504 timeout; 500 misconfigured; 404 unknown path;
  405 other methods, or `HEAD` outside the health probes. Next.js `rewrites()` were rejected because their
  destinations are serialized into `.next/routes-manifest.json` at build time (verified:
  see Consequences), which would bake the API address into the image built in 01.4b.
- **Styling:** Tailwind CSS 4 with the system font stack (no web font download).
- **Language and accessibility:** UI text in pt-BR (`<html lang="pt-BR">`), times shown in
  `America/Sao_Paulo`, skip link, one `h1`, a polite live region for the status, WCAG 2.2 AA
  checked with axe in Playwright.
- **Security headers:** a baseline Content-Security-Policy (`default-src 'self'`,
  `script-src 'self' 'unsafe-inline'`, `connect-src 'self'`, `frame-ancestors 'none'`,
  `object-src 'none'`), `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options: DENY`,
  `Permissions-Policy`, and no `X-Powered-By`. `/api/*` gets the stricter API policy
  above instead of the page policy.
- **Tooling:** pnpm workspace at the repository root (`apps/web`, `packages/*`); ESLint 9
  with `eslint-config-next`; Prettier; Vitest + Testing Library (coverage threshold 80% for
  lines and branches on `lib/` and `features/`); Playwright + axe against the production
  build and a stub API, with no retries (a flaky test fails the run).
- **Build output (task 01.4b):** `output: 'standalone'` with `outputFileTracingRoot` at
  the repository root, so the traced server includes the workspace package and the hoisted
  pnpm store. The container runs `node apps/web/server.js` (ADR-015). On the host,
  `make start-web` and the Playwright `webServer` keep `next start` on the same build:
  verified to serve `/`, `/_next/static/*` and the `/api` proxy correctly, with only the
  warning `"next start" does not work with "output: standalone" configuration`. Switching
  the host to the standalone server would need `.next/static` copied next to it on every
  build, for no gain in local development or tests.
- **Deferred:** ECharts and shadcn/ui are part of the decision in 00 §2 but are introduced
  with the first screen that needs them (Stage 05), not as unused dependencies now.

### Versions (task 01.4a)

All dependencies are exact versions in `package.json` and locked in `pnpm-lock.yaml`.
Runtime and tool versions are in [ADR-011](ADR-011-reproducible-builds-and-runtime-versions.md).

| Package | Version |
|---|---|
| next, eslint-config-next | 16.5.1 |
| react, react-dom | 19.3.1 |
| @tanstack/react-query | 5.108.7 |
| openapi-fetch / openapi-typescript | 0.17.0 / 7.13.0 |
| typescript | 5.9.3 |
| tailwindcss, @tailwindcss/postcss | 4.3.5 |
| eslint / prettier | 9.39.5 / 3.10.3 |
| vitest, @vitest/coverage-v8 | 5.1.2 |
| @vitejs/plugin-react / vite | 6.3.1 / 8.4.3 |
| jsdom | 31.3.0 |
| @testing-library/react / jest-dom / user-event | 16.3.3 / 8.0.0 / 14.6.15 |
| @playwright/test / @axe-core/playwright | 1.66.0 / 4.14.1 |
| @types/node / @types/react / @types/react-dom | 26.6.12 / 19.3.3 / 19.3.0 |

### Orchestrator decisions (owner may override)

- Split of 01.4 into 01.4a and 01.4b.
- Node 26 LTS, pnpm 12.30.1, 7-day `minimumReleaseAge` (see ADR-011).
- Make targets with `-web`/`-api` suffixes and aggregate `setup`/`lint`/`test`/`format`/`audit`.
- The workflow display name becomes "CI" (file name unchanged, see ADR-014).
- Dependabot does not ignore Next.js or React majors.
- The CSP baseline with `'unsafe-inline'` scripts is accepted as debt.

## Consequences

- The API address is runtime configuration: verified by building with a temporary
  `rewrites()` and `API_INTERNAL_URL=http://127.0.0.1:8000`, then starting with
  `API_INTERNAL_URL=http://127.0.0.1:18099` (nothing listening). The rewritten request was
  still sent to `:8000` (200 `ready`) and `routes-manifest.json` contained `127.0.0.1:8000`.
  The Route Handler has no such coupling. The experiment was not committed.
- The proxy only forwards `GET`/`HEAD`. Write endpoints will need an explicit decision
  (CSRF, body limits) when they exist.
- `'unsafe-inline'` in `script-src` is required by Next.js inline bootstrap scripts without
  nonces. A nonce-based CSP needs dynamic rendering of every page; tracked as debt.
- TypeScript stays on 5.9 because `eslint-config-next`'s TypeScript ESLint peer range
  excludes 6 and 7. ESLint stays on 9 (marked deprecated upstream) because the plugins in
  `eslint-config-next` do not support ESLint 10 yet. Dependabot ignores those majors.
- Playwright downloads Chromium in CI on every `web-e2e` run (no cache).
- The host (`next start`) and the image (`node server.js`) run different entrypoints of
  the same `next build`. Playwright tests the host one; the image is smoke-tested in the
  CI `web-container` job and in `make dev`.
- `server-only` is not used: server modules are only imported by the Route Handler, and
  the proxy code is unit tested in Node.

## References

- [docs/00-architecture.md §2](../00-architecture.md), [docs/01-setup.md](../01-setup.md)
- [ADR-011](ADR-011-reproducible-builds-and-runtime-versions.md),
  [ADR-013](ADR-013-openapi-contract-artifact.md),
  [ADR-014](ADR-014-ci-pipeline-github-actions.md)
- [apps/web/README.md](../../apps/web/README.md),
  [packages/api-client/README.md](../../packages/api-client/README.md)
