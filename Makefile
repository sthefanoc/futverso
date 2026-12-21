# Futverso developer commands.
# Host targets run inside apps/api through `uv run`; a root .env file, when present, is
# passed to uv with --env-file and is never required.
# Docker targets (dev, down, build, logs, ps, dev-migrate, clean-volumes) drive compose.yaml;
# Compose reads the same .env for variable interpolation only.

.DEFAULT_GOAL := help
SHELL := /bin/bash

API_DIR := apps/api
ENV_FILE := $(if $(wildcard .env),--env-file $(abspath .env),)
UV_RUN := uv run $(ENV_FILE)
GITLEAKS ?= gitleaks
# Baked into the API image (/api/v1/version). Scoped to Compose commands only, so host
# `uv run` processes and tests never inherit it. Reflects HEAD, not uncommitted changes.
GIT_COMMIT_SHA ?= $(shell git rev-parse HEAD 2>/dev/null)
COMPOSE := GIT_COMMIT_SHA=$(GIT_COMMIT_SHA) docker compose
SERVICE ?=

.PHONY: help setup lock-check lint format test test-integration test-all migrate migrate-check \
	openapi openapi-check audit secrets-scan dev-api dev down build logs ps dev-migrate \
	clean-volumes seed-demo

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

setup: ## Install the locked Python environment (uv sync --locked)
	cd $(API_DIR) && uv sync --locked

lock-check: ## Fail if apps/api/uv.lock is out of sync with pyproject.toml (uv lock --check)
	cd $(API_DIR) && uv lock --check

lint: ## Ruff lint, Ruff format check and Pyright
	cd $(API_DIR) && $(UV_RUN) ruff check .
	cd $(API_DIR) && $(UV_RUN) ruff format --check .
	cd $(API_DIR) && $(UV_RUN) pyright

format: ## Apply Ruff fixes and formatting
	cd $(API_DIR) && $(UV_RUN) ruff check --fix .
	cd $(API_DIR) && $(UV_RUN) ruff format .

test: ## Unit and API tests (no database required)
	cd $(API_DIR) && $(UV_RUN) pytest -m "not integration"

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

# Dependency vulnerability audit of uv.lock (runtime and dev groups) against the OSV
# database (api.osv.dev). Needs network access; a lookup failure fails the target.
# `uv audit` is a preview command in uv 0.11; --preview-features acknowledges that.
# Ignored advisories: none. Add `--ignore <ID>` here only with the ID and a justification.
audit: ## Audit locked dependencies for known vulnerabilities (uv audit, OSV)
	cd $(API_DIR) && uv audit --locked --preview-features audit-command

secrets-scan: ## Scan the full git history for secrets (gitleaks, must be on PATH)
	@command -v $(GITLEAKS) >/dev/null 2>&1 || { \
		echo "error: gitleaks not found on PATH (set GITLEAKS=/path/to/gitleaks)." >&2; \
		echo "Install it from https://github.com/gitleaks/gitleaks/releases" >&2; \
		exit 127; }
	$(GITLEAKS) git --redact --exit-code 1 --no-banner .

dev-api: ## Run the API with auto-reload on http://127.0.0.1:8000
	cd $(API_DIR) && $(UV_RUN) uvicorn futverso.main:create_app --factory --reload --no-access-log

dev: ## Build and start the Docker Compose stack (postgres, redis, migrate, api) and wait for health
	$(COMPOSE) up --detach --build --wait --wait-timeout 120

down: ## Stop the Docker Compose stack (data volumes are kept)
	$(COMPOSE) down

build: ## Build the API image (futverso-api:local) through Docker Compose
	$(COMPOSE) build

logs: ## Follow Compose logs (all services, or SERVICE=api|migrate|postgres|redis)
	$(COMPOSE) logs --follow --tail=200 $(SERVICE)

ps: ## Show the status of the Compose services
	$(COMPOSE) ps --all

dev-migrate: ## Build the API image and re-run the one-shot migration against the Compose database
	$(COMPOSE) build api
	$(COMPOSE) run --rm migrate

clean-volumes: ## DESTRUCTIVE: delete the Compose data volumes (requires CONFIRM=yes)
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "this deletes the futverso_postgres-data and futverso_redis-data volumes; re-run with CONFIRM=yes" >&2; \
		exit 1; \
	fi
	$(COMPOSE) down --volumes --remove-orphans

seed-demo: ## Load demo data (none yet: see the message)
	@echo "No demo data yet: domain models arrive in Stage 02 and licensed fixtures in Stage 03."
