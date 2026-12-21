# syntax=docker/dockerfile:1

# Futverso web image: the Next.js standalone server (apps/web) for the local Compose stack.
# Build context is the repository root (pnpm workspace); the context is filtered by
# apps/web/Dockerfile.dockerignore. The node base is pinned by tag and index digest and is
# written out in every stage (not through an ARG) so Dependabot can update it.
#
#   docker build -f apps/web/Dockerfile -t futverso-web:local .
#
# Runtime configuration: API_INTERNAL_URL (server-only address of the API used by the
# same-origin /api proxy, read per request). Nothing about the API is baked in at build time.

# ---------------------------------------------------------------------------------------
# deps: install the locked workspace dependencies (cached until a manifest changes).
# ---------------------------------------------------------------------------------------
FROM node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS deps

ENV NEXT_TELEMETRY_DISABLED=1 \
    PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH

# Optional BuildKit secret `build_ca`: an extra CA bundle for building behind a
# TLS-intercepting proxy (see README). It is mounted only during the RUN step and never
# stored in a layer; npm and pnpm read it through NODE_EXTRA_CA_CERTS.

# Node 26 ships no Corepack: install the pnpm version pinned in package.json#packageManager.
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi \
    && npm install --global --no-fund --no-audit pnpm@12.30.1

WORKDIR /repo

# NODE_ENV stays unset here: the build needs the dev dependencies (TypeScript, Tailwind).
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .nvmrc ./
COPY apps/web/package.json apps/web/package.json
COPY packages/api-client/package.json packages/api-client/package.json
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi \
    && pnpm config set store-dir /pnpm/store \
    && pnpm install --frozen-lockfile --filter @futverso/web...

# ---------------------------------------------------------------------------------------
# build: compile the standalone server (apps/web/.next/standalone).
# ---------------------------------------------------------------------------------------
FROM deps AS build

COPY tsconfig.base.json ./
COPY packages/api-client/ packages/api-client/
COPY apps/web/ apps/web/
RUN pnpm --filter @futverso/web build

# ---------------------------------------------------------------------------------------
# runtime: only the traced server files; runs as a fixed non-root UID/GID.
# ---------------------------------------------------------------------------------------
FROM node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS runtime

RUN groupadd --system --gid 10001 futverso \
    && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin futverso

WORKDIR /app

# Application files stay owned by root and are not writable by the app user.
COPY --from=build /repo/apps/web/.next/standalone/ ./
COPY --from=build /repo/apps/web/.next/static/ ./apps/web/.next/static/
# apps/web has no public/ directory yet; copy it here when one is added:
# COPY --from=build /repo/apps/web/public/ ./apps/web/public/

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

# Declared late so a new commit does not invalidate the build layers.
ARG GIT_COMMIT_SHA=
LABEL org.opencontainers.image.source="https://github.com/sthefanoc/futverso" \
      org.opencontainers.image.revision="${GIT_COMMIT_SHA}"

USER 10001:10001

EXPOSE 3000

# Node's built-in fetch (no curl in the image). Checks the prerendered homepage only, so
# the web container stays healthy when the API is down (the proxy then answers 502).
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/',{signal:AbortSignal.timeout(2000)}).then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]

CMD ["node", "apps/web/server.js"]
