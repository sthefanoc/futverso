# Futverso developer commands.
# API host targets (*-api, test-*, migrate*, openapi*, dev-api) run inside apps/api through
# `uv run`; a root .env file, when present, is passed to uv with --env-file and is never
# required. Web targets (*-web, client*) run the pnpm workspace (apps/web, packages/*).
# setup, lint, format, test and audit aggregate the API and web variants.
# Docker targets (dev, dev-workers, worker-smoke, down, build, logs, ps, dev-migrate,
# clean-volumes, compose-smoke) drive compose.yaml (postgres, redis, migrate, api, web, and
# the optional worker and beat of the "workers" profile); Compose reads the same .env for
# variable interpolation only.

.DEFAULT_GOAL := help
SHELL := /bin/bash

API_DIR := apps/api
ENV_FILE := $(if $(wildcard .env),--env-file $(abspath .env),)
UV_RUN := uv run $(ENV_FILE)
GITLEAKS ?= gitleaks
# Baked into the API image (/api/v1/version) and the web image's OCI labels. Scoped to
# Compose commands only, so host `uv run` processes and tests never inherit it. Reflects
# HEAD, not uncommitted changes.
GIT_COMMIT_SHA ?= $(shell git rev-parse HEAD 2>/dev/null)
COMPOSE := GIT_COMMIT_SHA=$(GIT_COMMIT_SHA) docker compose
# Includes the optional worker and beat services so `down`/`clean-volumes` also stop them.
COMPOSE_ALL := $(COMPOSE) --profile workers --profile fictional-feed
SERVICE ?=
PNPM ?= pnpm
WEB_PORT ?= 3000
# Server-only address of the API used by the web app's same-origin /api proxy.
API_INTERNAL_URL ?= http://127.0.0.1:8000
export NEXT_TELEMETRY_DISABLED := 1
REQUIRE_PNPM = @command -v $(PNPM) >/dev/null 2>&1 || { \
	echo "error: pnpm not found on PATH (Node 26 LTS + pnpm 12.30.1, see README)." >&2; \
	exit 127; }

.PHONY: help setup setup-api setup-web lock-check lint lint-api lint-web format format-api \
	format-web test test-api test-web test-integration test-all migrate migrate-check openapi \
	openapi-check client client-check audit audit-api audit-web secrets-scan dev-api dev-web \
	dev-worker build-web start-web e2e-web dev dev-workers worker-smoke down build logs ps \
	dev-migrate clean-volumes compose-smoke seed-demo ingest-sync ingest-approve ingest-report \
	ingest-job ingest-backfill

help: ## Show available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

setup: setup-api setup-web ## Install the locked API (uv) and web (pnpm) environments

setup-api: ## Install the locked Python environment (uv sync --locked)
	cd $(API_DIR) && uv sync --locked

setup-web: ## Install the locked Node workspace (pnpm install --frozen-lockfile)
	$(REQUIRE_PNPM)
	$(PNPM) install --frozen-lockfile

lock-check: ## Fail if apps/api/uv.lock is out of sync with pyproject.toml (uv lock --check)
	cd $(API_DIR) && uv lock --check

lint: lint-api lint-web ## Lint, format-check and type-check the API and the web workspace

lint-api: ## Ruff lint, Ruff format check and Pyright
	cd $(API_DIR) && $(UV_RUN) ruff check .
	cd $(API_DIR) && $(UV_RUN) ruff format --check .
	cd $(API_DIR) && $(UV_RUN) pyright

lint-web: ## ESLint, Prettier check and TypeScript type check (web and api-client)
	$(REQUIRE_PNPM)
	$(PNPM) lint
	$(PNPM) format:check
	$(PNPM) typecheck

format: format-api format-web ## Apply formatting to the API and the web workspace

format-api: ## Apply Ruff fixes and formatting
	cd $(API_DIR) && $(UV_RUN) ruff check --fix .
	cd $(API_DIR) && $(UV_RUN) ruff format .

format-web: ## Apply Prettier formatting to the web workspace
	$(REQUIRE_PNPM)
	$(PNPM) format

test: test-api test-web ## API unit tests and web unit tests (no database required)

test-api: ## API unit and API tests (no database required)
	cd $(API_DIR) && $(UV_RUN) pytest -m "not integration"

test-web: ## Vitest unit tests (api-client, and web with a coverage threshold)
	$(REQUIRE_PNPM)
	$(PNPM) test

test-integration: ## Integration tests against PostgreSQL (requires TEST_DATABASE_URL)
	cd $(API_DIR) && FUTVERSO_REQUIRE_DB="$${FUTVERSO_REQUIRE_DB:-1}" $(UV_RUN) pytest -m integration

test-all: ## All tests with coverage (fails under 85%)
	cd $(API_DIR) && $(UV_RUN) pytest --cov=futverso --cov-report=term-missing --cov-fail-under=85

migrate: ## Apply database migrations (alembic upgrade head)
	cd $(API_DIR) && $(UV_RUN) alembic upgrade head

migrate-check: ## Fail if the models and the migrated database schema drift (alembic check)
	cd $(API_DIR) && $(UV_RUN) alembic check

openapi: ## Export apps/api/openapi.json
	cd $(API_DIR) && $(UV_RUN) python -m futverso.cli.openapi export

openapi-check: ## Fail if apps/api/openapi.json is out of date
	cd $(API_DIR) && $(UV_RUN) python -m futverso.cli.openapi export --check

client: ## Regenerate packages/api-client/src/schema.gen.ts from apps/api/openapi.json
	$(REQUIRE_PNPM)
	$(PNPM) --filter @futverso/api-client generate

client-check: ## Fail if the generated TypeScript client is out of date with openapi.json
	$(REQUIRE_PNPM)
	$(PNPM) --filter @futverso/api-client check

# Dependency vulnerability audit of uv.lock (runtime and dev groups) against the OSV
# database (api.osv.dev). Needs network access; a lookup failure fails the target.
# `uv audit` is a preview command in uv 0.14; --preview-features acknowledges that.
# Ignored advisories: none. Add `--ignore <ID>` here only with the ID and a justification.
audit: audit-api audit-web ## Audit the API and web dependencies for known vulnerabilities

audit-api: ## Audit locked dependencies for known vulnerabilities (uv audit, OSV)
	cd $(API_DIR) && uv audit --locked --preview-features audit-command

# Web dependency audit against the npm registry advisories. Runtime dependencies fail on
# any severity (same policy as the API); dev tooling fails on high and critical.
# Ignored advisories: none. Add them under auditConfig in pnpm-workspace.yaml only with the
# GHSA ID and a justification.
audit-web: ## Audit the pnpm lockfile (runtime: any severity; dev tooling: high and above)
	$(REQUIRE_PNPM)
	$(PNPM) audit --prod
	$(PNPM) audit --dev --audit-level high

secrets-scan: ## Scan the full git history for secrets (gitleaks, must be on PATH)
	@command -v $(GITLEAKS) >/dev/null 2>&1 || { \
		echo "error: gitleaks not found on PATH (set GITLEAKS=/path/to/gitleaks)." >&2; \
		echo "Install it from https://github.com/gitleaks/gitleaks/releases" >&2; \
		exit 127; }
	$(GITLEAKS) git --redact --exit-code 1 --no-banner .

dev-api: ## Run the API with auto-reload on http://127.0.0.1:8000
	cd $(API_DIR) && $(UV_RUN) uvicorn futverso.main:create_app --factory --reload --no-access-log

dev-worker: ## Run a Celery worker on the host (REDIS_URL from .env; e.g. the Compose Redis)
	cd $(API_DIR) && $(UV_RUN) celery -A futverso.workers.celery_app worker --loglevel=INFO --concurrency=1

dev-web: ## Run the web app with hot reload on http://localhost:3000 (WEB_PORT, API_INTERNAL_URL)
	$(REQUIRE_PNPM)
	API_INTERNAL_URL=$(API_INTERNAL_URL) $(PNPM) --filter @futverso/web exec next dev --port $(WEB_PORT)

build-web: ## Production build of the web app (next build)
	$(REQUIRE_PNPM)
	$(PNPM) --filter @futverso/web build

# next build emits standalone output (for the container image); `next start` still serves the
# same build on the host and only prints a warning about it (apps/web/README.md).
start-web: ## Serve the production build on http://localhost:3000 (WEB_PORT; run build-web first)
	$(REQUIRE_PNPM)
	API_INTERNAL_URL=$(API_INTERNAL_URL) $(PNPM) --filter @futverso/web exec next start --port $(WEB_PORT)

e2e-web: build-web ## Playwright end-to-end tests against the production build and a stub API
	$(REQUIRE_PNPM)
	$(PNPM) --filter @futverso/web e2e

dev: ## Build and start the Docker Compose stack (postgres, redis, migrate, api, web) and wait for health
	$(COMPOSE) up --detach --build --wait --wait-timeout 120

dev-workers: ## Like dev, plus the Celery worker and beat (profile "workers")
	$(COMPOSE) --profile workers up --detach --build --wait --wait-timeout 180

worker-smoke: ## Send futverso.system.ping to the Compose worker and wait for the result
	$(COMPOSE) --profile workers exec -T worker python -m futverso.cli.worker_smoke --timeout 30

down: ## Stop the Docker Compose stack, workers included (data volumes are kept)
	$(COMPOSE_ALL) down --remove-orphans

build: ## Build the API and web images (futverso-api:local, futverso-web:local) through Docker Compose
	$(COMPOSE) build

logs: ## Follow Compose logs (all, or SERVICE=api|web|migrate|postgres|redis|worker|beat|fictional-feed)
	$(COMPOSE_ALL) logs --follow --tail=200 $(SERVICE)

ps: ## Show the status of the Compose services
	$(COMPOSE_ALL) ps --all

dev-migrate: ## Build the API image and re-run the one-shot migration against the Compose database
	$(COMPOSE) build api
	$(COMPOSE) run --rm migrate

clean-volumes: ## DESTRUCTIVE: delete the Compose data volumes (requires CONFIRM=yes)
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "this deletes the futverso_postgres-data and futverso_redis-data volumes; re-run with CONFIRM=yes" >&2; \
		exit 1; \
	fi
	$(COMPOSE_ALL) down --volumes --remove-orphans

# Runs in its own Compose project (futverso-smoke) and always deletes that project's volumes;
# the `futverso` development stack and its data are never touched. Uses the same loopback
# ports, so stop `make dev` first. COMPOSE_SMOKE_FILES adds machine-local compose overrides.
compose-smoke: ## Full-stack smoke test in a throwaway Compose project (same script as CI)
	GIT_COMMIT_SHA=$(GIT_COMMIT_SHA) scripts/compose-smoke.sh

# Fictional data only (ADR-021): refused unless APP_ENV is local or test. Idempotent: a second
# run publishes nothing. SEED_ARGS=--dry-run validates everything and keeps nothing.
SEED_ARGS ?=
seed-demo: ## Load the fictional demo dataset (two editions and a playoff; local/test only)
	cd $(API_DIR) && $(UV_RUN) python -m futverso.cli.admin seed-demo $(SEED_ARGS)

# Stage and reconcile a fictional feed (ADR-023), e.g. after `make seed-demo`:
#   make ingest-sync INGEST_ARGS="futverso-demo-feed-2032.csv --source futverso-demo \
#     --season-ref 2032 --actor cli:you"
#   make ingest-approve INGEST_ARGS="--source futverso-demo --season-ref 2032 \
#     --actor cli:you --dry-run"
#   make ingest-report INGEST_ARGS="--source futverso-demo --season-ref 2032"
# Feed files are read from INGEST_FILES_DIR (default: the packaged fictional feeds).
INGEST_ARGS ?=
ingest-sync: ## Stage and reconcile a feed file of a synthetic source (INGEST_ARGS=...)
	cd $(API_DIR) && $(UV_RUN) python -m futverso.cli.admin ingest sync $(INGEST_ARGS)

ingest-approve: ## Publish a scope's reconciled records as one release (INGEST_ARGS=...)
	cd $(API_DIR) && $(UV_RUN) python -m futverso.cli.admin ingest approve $(INGEST_ARGS)

ingest-report: ## Print a scope's latest run, counts, open issues and unmapped keys
	cd $(API_DIR) && $(UV_RUN) python -m futverso.cli.admin ingest report $(INGEST_ARGS)

# Run one scheduled ingestion sync on the Compose worker and wait for it (ADR-027), e.g.
#   make ingest-job INGEST_ARGS="--source futverso-demo --season-ref 2032 \
#     --file futverso-demo-feed-2032.csv"
ingest-job: ## Run one scheduled ingestion sync on the Compose worker (INGEST_ARGS=...)
	$(COMPOSE) --profile workers exec -T worker python -m futverso.cli.ingest_job $(INGEST_ARGS)

# Backfill the seasons of a synthetic source from the fictional HTTP feed (ADR-028), inside
# the Compose api container, e.g. after `make dev` and `make seed-demo`:
#   make ingest-backfill INGEST_ARGS="--source futverso-demo --http \
#     --competition-ref liga-ficticia-demo --actor cli:you [--resume] [--dry-run]"
# Starts the fictional-feed service (profile "fictional-feed", no published port) first.
# The api service has no INGEST_HTTP_* defaults (ADR-015): the fictional feed's values are
# passed to this one command only. Its key is read from the feed container (the same .env
# interpolation) and handed over through the environment, never on the command line.
FICTIONAL_FEED_ENV := -e INGEST_HTTP_BASE_URL=http://feed.futverso.example:8080/v1 \
	-e INGEST_HTTP_ALLOWED_HOSTS=feed.futverso.example -e INGEST_HTTP_MIN_INTERVAL_SECONDS=0 \
	-e INGEST_HTTP_API_KEY
ingest-backfill: ## Backfill a synthetic source's seasons on the Compose api (INGEST_ARGS=...)
	$(COMPOSE) --profile fictional-feed up --detach --wait --wait-timeout 60 fictional-feed
	@key="$$($(COMPOSE) --profile fictional-feed exec -T fictional-feed \
		printenv FICTIONAL_FEED_API_KEY)" && \
	INGEST_HTTP_API_KEY="$$key" $(COMPOSE) exec -T $(FICTIONAL_FEED_ENV) api \
		python -m futverso.cli.admin ingest backfill $(INGEST_ARGS)
