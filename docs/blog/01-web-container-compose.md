---
title: "Shipping a Next.js workspace app as a container, without baking in the API address"
slug: web-container-compose
date: 2026-12-21
tags: [nextjs, docker, docker-compose, pnpm, security]
summary: "How Futverso packages its Next.js web app, a member of a pnpm workspace, into a non-root standalone image built from the repository root, runs it next to the API in Docker Compose with the API address read at runtime, and what the measurements say about size, build time and failure behaviour."
status: draft
---

# Shipping a Next.js workspace app as a container, without baking in the API address

## Context

Futverso is a football analytics, simulation and games platform built as a modular
monolith: a FastAPI API, PostgreSQL, and a Next.js web app. Task 01.3 put the API,
PostgreSQL and Redis into a Docker Compose stack. Task 01.4a built the web app: one page in
Brazilian Portuguese that shows whether the API is up, a TypeScript client generated from
the API's OpenAPI contract, and a same-origin `/api/*` proxy so the browser never talks to
the API directly.

The web app still ran only on the host. Task 01.4b gives it a container image and a `web`
service in Compose, so `make dev` starts the whole product.

## Problem

Three constraints shape the image:

1. **The app is a workspace member.** `apps/web` depends on `@futverso/api-client`
   (`packages/api-client`), and there is one `pnpm-lock.yaml` at the repository root. An
   image built from `apps/web` alone cannot install the locked dependencies.
2. **The API address is runtime configuration.** In 01.4a we showed that Next.js
   `rewrites()` serialise their destination into `.next/routes-manifest.json` at build
   time. That is why the proxy is a Route Handler that reads `API_INTERNAL_URL` per
   request. The image must keep that property: the same image has to work in Compose
   (`http://api:8000`) and anywhere else.
3. **Same security baseline as the API image:** pinned base by digest, non-root user,
   nothing but the runtime in the final stage, no secrets in layers.

## Alternatives considered

- **Run `next start` with the full `node_modules`.** Simple, but the final image then
  carries every dev dependency (TypeScript, ESLint, Vitest, Playwright's package) and pnpm.
- **`output: 'standalone'`.** Next.js traces the files the server actually imports and
  writes a self-contained `server.js` tree. Chosen. In a workspace, tracing must start at
  the repository root (`outputFileTracingRoot`), otherwise the workspace package and pnpm's
  hoisted store are left out.
- **Build context `apps/web` plus a pre-built tarball of the client package.** Avoids a
  root context, but adds a packaging step that drifts from what developers run. We used the
  repository root as context and an allowlist `.dockerignore` instead.
- **Alpine base.** Smaller, but musl. We kept Debian slim (`trixie`), like the API, so
  native modules use the same glibc builds as CI.

## Implementation

### The image

`apps/web/Dockerfile` has three stages:

- **deps:** installs pnpm 12.30.1 with npm (Node 26 no longer bundles Corepack), copies
  only the manifests and the lockfile, and runs
  `pnpm install --frozen-lockfile --filter @futverso/web...` with a BuildKit cache mount
  for the pnpm store. This layer is only rebuilt when a manifest or the lockfile changes.
- **build:** copies `tsconfig.base.json`, the client package and the app, then runs
  `next build`.
- **runtime:** a fresh `node:26.15.1-trixie-slim` (pinned by digest), the standalone tree
  and `.next/static`, a `futverso` user with UID/GID 10001 (the same as the API), and
  `CMD ["node", "apps/web/server.js"]`.

The build context is the repository root, filtered by
`apps/web/Dockerfile.dockerignore`. BuildKit picks up a `.dockerignore` named after the
Dockerfile, so the API's build is unaffected. It starts with `*` and re-includes only what
the build reads: the root manifests and lockfile, `tsconfig.base.json`,
`packages/api-client/` and `apps/web/`, minus `node_modules`, `.next`, test reports and
`.env*` files.

Some details matter more than they look:

- `HOSTNAME=0.0.0.0`. The standalone server binds to `HOSTNAME`. Docker sets that variable
  to the container ID, so without the override the server would listen on an address
  nothing reaches through the published port.
- The healthcheck uses Node's built-in `fetch` against `/`, because the slim base has no
  curl. It checks the prerendered page, not the API. When the API is down the web container
  stays healthy and the proxy answers with a 502 Problem Details document. That is a better
  failure mode than Compose restarting the web server.
- `GIT_COMMIT_SHA` is declared after the build stages and only sets the OCI `revision`
  label, so a new commit does not invalidate the cached install and build layers.
- Behind a TLS-intercepting proxy, the optional BuildKit secret `build_ca` is exported as
  `NODE_EXTRA_CA_CERTS` for the npm and pnpm steps only. It never lands in a layer:
  `docker history --no-trunc` shows no certificate, proxy or secret strings.

### The stack

```yaml
web:
  image: futverso-web:local
  build:
    context: .
    dockerfile: apps/web/Dockerfile
    args:
      GIT_COMMIT_SHA: ${GIT_COMMIT_SHA:-}
  environment:
    API_INTERNAL_URL: http://api:8000
  depends_on:
    api:
      condition: service_healthy
  ports:
    - "127.0.0.1:${WEB_PORT:-3000}:3000"
  restart: unless-stopped
```

`API_INTERNAL_URL` is an `environment` entry, not a build argument. The browser only ever
sees `http://localhost:3000`, and the Compose network name `api` never reaches it.

### The host keeps `next start`

With `output: 'standalone'`, `next start` prints
`"next start" does not work with "output: standalone" configuration`. We checked what
actually happens on a standalone build: `/` returns 200, static chunks return 200 and the
`/api` proxy behaves the same. So `make start-web` and the Playwright suite keep using
`next start`. Switching them to `server.js` would mean copying `.next/static` next to it
after every build, for no gain. The image's entrypoint is covered by the CI smoke test
instead.

### CI

A new `web-container` job lints the Dockerfile with hadolint, builds the image from the
repository root and checks that it does not run as root. It then starts the container with
`API_INTERNAL_URL` pointing at a closed port and asserts three things: the container turns
healthy, `/` contains `lang="pt-BR"`, and `/api/health/ready` answers
`502 application/problem+json`. The full `docker compose up` test with the API is part of
task 01.5. Dependabot gets a `docker` entry for `/apps/web`: minor and patch updates of the
Node base, no majors.

## Tests and results

All numbers come from runs on 2026-12-21 (Docker Engine 29.9.3, Compose v5.7.1, linux/amd64).

| Check | Result |
|---|---|
| Cold image build (base already pulled, empty pnpm cache) | 27.9 s |
| Rebuild after changing one page | 7 s, dependency install layer cached |
| Image size | 288 MB on the CI runner; 408 MB in the local containerd store, which counts compressed content plus unpacked layers |
| Of which | Node base 358 MB; `/app` 37 MB, including a 19 MB `sharp`/libvips binary |
| `make dev` from empty volumes, no web image | exit 0 in 22 s, all services healthy |
| Through `localhost:3000` | `/` 200 in pt-BR; `/api/health/ready` 200 `ready`; `/api/v1/version` reports HEAD |
| API stopped | `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE`; web stays healthy |
| PostgreSQL stopped | `/api/health/ready` 503 `not_ready` |
| No `API_INTERNAL_URL` | 500 `PROXY_MISCONFIGURED`; the log names the variable, never a value |
| Runtime user | UID 10001; `docker compose stop web` in 277 ms |
| Regression | 11 + 67 unit tests, 18 Playwright tests, 103 API tests passed |

In GitHub Actions the `web-container` job took 48 s, of which the image build from an empty cache took 37 s and the smoke test 6 s; all nine CI jobs passed ([run 50855199945](https://github.com/sthefanoc/futverso/actions/runs/50855199945)).

## Trade-offs and limitations

- **Size.** Most of the image (288 MB on the CI runner) is the Node base (the `node` binary alone is 147 MB). The
  app adds 37 MB. About half of that is `sharp`'s libvips, which Next.js traces even though
  the app does not optimise images yet. A distroless base or excluding `sharp` are options
  if deployment size starts to matter.
- **Two entrypoints.** The host runs `next start` and the image runs `server.js` from the
  same build. Playwright only exercises the first; the CI smoke test covers the second.
- **amd64 only.** Every build and test here ran on linux/amd64. The base image is
  multi-arch, but arm64 (Apple silicon) is untested.
- **Docker Hub.** The base comes from Docker Hub, and anonymous pulls can be rate-limited
  (HTTP 429). That affects local builds and CI alike.
- **Node patch.** The image runs Node 26.15.1, while CI's host jobs resolve whatever 26.x
  `actions/setup-node` serves (26.13.1 so far). Pinning the CI patch is an open decision.

## Lessons learned

- In a pnpm workspace, the standalone output is only correct when tracing starts at the
  workspace root. The resulting tree mirrors the repository (`apps/web/server.js`), so the
  `COPY` paths and `CMD` must follow that layout.
- `HOSTNAME` is a trap: Docker sets it to the container ID, and the Next.js standalone
  server binds to it.
- A healthcheck that depends on the API would turn an API outage into a web restart loop.
  Checking the page keeps the failure visible to users (a clear error state) instead of a
  dead port.
- Warnings deserve measurement, not reflexes. The `next start` warning looked like a
  blocker, and a two-minute experiment showed it was not.

## Next steps

Task 01.5 adds the Celery worker and beat, a full `docker compose up` smoke test in CI that
covers the API and web together, and closes Stage 01.
