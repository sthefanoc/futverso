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

The API must be running on `API_INTERNAL_URL` (default `http://127.0.0.1:8000` in
development). In production (`NODE_ENV=production`) the variable is required; without it
the proxy answers 500 `PROXY_MISCONFIGURED` and logs the problem once.

## How the browser reaches the API

The browser only calls its own origin. `app/api/[...path]/route.ts` proxies:

| Browser path | Upstream |
|---|---|
| `/api/v1/<path>` | `${API_INTERNAL_URL}/api/v1/<path>` |
| `/api/health/live`, `/api/health/ready` | `${API_INTERNAL_URL}/health/live`, `/health/ready` |

Only `GET` and `HEAD` are forwarded (others: 405). Encoded slashes, backslashes and dot
segments are rejected (404). Request headers forwarded: `accept`, `accept-language`,
`if-none-match`, `x-request-id` (a new one is generated if missing or malformed). Response
headers kept: `content-type`, `cache-control`, `etag`, `retry-after`, `x-request-id`.
Errors are Problem Details: 502 `UPSTREAM_UNAVAILABLE`, 504 `UPSTREAM_TIMEOUT` (5 s),
500 `PROXY_MISCONFIGURED`, 404 `NOT_FOUND`, 405 `METHOD_NOT_ALLOWED`.
Upstream redirects (3xx other than 304) become 502, because `location` is not relayed
(it would expose the internal API address).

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
