# Futverso web (`apps/web`)

Next.js 16 (App Router) web app. Today it has one page in pt-BR: what Futverso will be and
a live API status widget. Decisions: [ADR-004](../../docs/adr/ADR-004-nextjs-react-typescript-frontend.md).

## Run

From the repository root (Node 26, pnpm 12.30.1; see the [root README](../../README.md)):

```bash
make setup-web
make dev-web                         # http://localhost:3000
make build-web start-web             # production build
```

`next build` emits standalone output (`output: 'standalone'`) for the container image.
`make start-web` (and the Playwright suite) still serve the same build with `next start`,
which prints `"next start" does not work with "output: standalone" configuration` and
then serves normally; the warning is expected.

The API must be running on `API_INTERNAL_URL` (default `http://127.0.0.1:8000` in
development). In production (`NODE_ENV=production`) the variable is required; without it
the proxy answers 500 `PROXY_MISCONFIGURED` and logs the problem once.

## Container image

`apps/web/Dockerfile` builds the production server image (`futverso-web:local`). Its build
context is the **repository root**, because the app depends on the workspace package
`@futverso/api-client` and on the root `pnpm-lock.yaml`; `apps/web/Dockerfile.dockerignore`
is an allowlist of the files the build needs. `make dev` builds and runs it as the Compose
`web` service; to build or run it alone:

```bash
docker build -f apps/web/Dockerfile -t futverso-web:local .
docker run --rm -p 127.0.0.1:3000:3000 -e API_INTERNAL_URL=http://host.docker.internal:8000 futverso-web:local
```

(On Linux add `--add-host=host.docker.internal:host-gateway`.)

- **Stages:** `deps` (pnpm 12.30.1 installs the locked dependencies of `@futverso/web`
  only, with a BuildKit cache for the pnpm store), `build` (`next build`), `runtime`
  (`.next/standalone` and `.next/static` only, `node apps/web/server.js`).
- **Base:** `node:26.15.1-trixie-slim`, pinned by digest (ADR-011); Dependabot proposes
  minor and patch updates.
- **Runtime:** non-root user `futverso` (UID/GID 10001), `NODE_ENV=production`,
  `HOSTNAME=0.0.0.0`, `PORT=3000`, telemetry off, a healthcheck on `/` with Node's built-in
  `fetch` (no curl in the image).
- **Configuration:** `API_INTERNAL_URL` is read at runtime, per request; it is not a build
  argument. Compose sets it to `http://api:8000`. Without it the `/api` proxy answers 500
  `PROXY_MISCONFIGURED`.
- **Commit:** the optional `GIT_COMMIT_SHA` build argument only sets the OCI
  `org.opencontainers.image.revision` label.
- **TLS-intercepting proxy:** pass the proxy CA as the optional BuildKit secret
  `build_ca`; it is exported as `NODE_EXTRA_CA_CERTS` for the npm and pnpm downloads only
  and never stored in a layer:
  `docker build --secret id=build_ca,src=/path/to/proxy-ca.pem -f apps/web/Dockerfile .`

## How the browser reaches the API

The browser only calls its own origin. `app/api/[...path]/route.ts` proxies:

| Browser path | Upstream |
|---|---|
| `/api/v1/<path>` | `${API_INTERNAL_URL}/api/v1/<path>` |
| `/api/health/live`, `/api/health/ready` | `${API_INTERNAL_URL}/health/live`, `/health/ready` |

Only `GET` is forwarded, plus `HEAD` for the two health probes (the API's `/api/v1` routes
are GET-only, so `HEAD` there is a 405 with `Allow: GET`; other methods: 405 with
`Allow: GET, HEAD`). Encoded slashes, backslashes and dot
segments are rejected (404). Request headers forwarded: `accept`, `accept-language`,
`if-none-match`, `x-request-id` (a new one is generated if missing or malformed). Response
headers kept: `content-type`, `cache-control`, `etag`, `retry-after`, `x-request-id`.
Errors are Problem Details: 502 `UPSTREAM_UNAVAILABLE`, 504 `UPSTREAM_TIMEOUT`,
500 `PROXY_MISCONFIGURED`, 404 `NOT_FOUND`, 405 `METHOD_NOT_ALLOWED`.

- **Deadline:** one 5 s timeout covers the whole exchange. The upstream body is buffered
  (at most 1 MiB) before anything is sent, so a slow body is a 504, never a truncated 200.
  A larger body is a 502.
- **Content types:** only `application/json` and `application/problem+json` bodies are
  relayed. Anything else (for example `text/html`) is a 502, so the API can never serve a
  document that runs on the web origin.
- **Response lockdown:** every `/api/*` response carries
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; sandbox` and
  `X-Content-Type-Options: nosniff` (set by the proxy and by `next.config.ts`).
- **Redirects:** upstream 3xx (other than 304) become 502, because `location` is not
  relayed (it would expose the internal API address).
- **Framework errors:** a few malformed requests never reach the Route Handler. An invalid
  percent-encoding such as `/api/v1/%E0%A4%A` and the `TRACE` method get a plain-text
  `500 Internal Server Error` from Next.js instead of Problem Details (the `TRACE`
  response still carries the `/api` CSP; the invalid-encoding one does not). No upstream
  call is made in either case.

`API_INTERNAL_URL` is read per request (not baked into the build), must be an `http`/`https`
origin without credentials, path, query or fragment, and is never logged.

## Layout

```text
app/                      layout, page, not-found, providers, API proxy route
components/               skip link, header, footer
features/system-status/   readiness hook (TanStack Query) and status widget
lib/api/                  browser API client (same-origin)
lib/server/               proxy and configuration (server only)
tests/e2e/                Playwright specs and the stub API
```

## Tests

```bash
make test-web     # Vitest + Testing Library, coverage >= 80% (lines, branches) on lib/ and features/
make e2e-web      # next build, then Playwright on desktop (1280x800) and mobile (360x740)
```

The end-to-end suite starts `tests/e2e/stub-api.mjs` on `127.0.0.1:18080` (switchable
between ready, not ready and down) and `next start` on `127.0.0.1:3100`. It checks the
three status states and the retry button, the skip link and layout, security headers,
proxy errors and WCAG 2.2 AA with axe. Set `PW_CHROMIUM_EXECUTABLE` to use an installed
Chromium instead of the one Playwright downloads.

## Security headers

Set in `next.config.ts` for every path: Content-Security-Policy (`script-src 'self'
'unsafe-inline'`; a nonce-based policy is debt), `X-Content-Type-Options: nosniff`,
`Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`,
`Permissions-Policy`, and no `X-Powered-By`.
