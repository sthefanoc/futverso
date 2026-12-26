#!/usr/bin/env bash
# Full-stack Docker Compose smoke test (task 01.5b, ADR-014/ADR-015).
#
# Builds the images, starts every service (worker, beat and the fictional HTTP feed
# included) in a DEDICATED
# Compose project, probes the stack end to end and always removes that project's
# containers, networks and volumes on exit. It never touches the `futverso` development
# project or its data volumes.
#
#   make compose-smoke
#
# Environment (all optional):
#   COMPOSE_SMOKE_PROJECT     Compose project name (default: futverso-smoke)
#   COMPOSE_SMOKE_FILES       extra compose files, colon-separated, appended after
#                             compose.yaml (e.g. a machine-local build override)
#   GIT_COMMIT_SHA            commit expected from /api/v1/version (default: git HEAD)
#   WORKER_HEARTBEAT_SECONDS  beat heartbeat interval inside the smoke stack (default: 5)
# Ports, the database user, name and password are read from the resolved Compose
# configuration (`docker compose config`), so values from the root .env apply as they do
# for `make dev`.
#   GITHUB_STEP_SUMMARY       when set (GitHub Actions), a results table is appended to it
#
# Requires docker (with Compose v2), curl and jq. Exit code 0 only if every probe passed.

set -euo pipefail

cd "$(dirname "$0")/.."

PROJECT="${COMPOSE_SMOKE_PROJECT:-futverso-smoke}"
GIT_COMMIT_SHA="${GIT_COMMIT_SHA:-$(git rev-parse HEAD)}"
WORKER_HEARTBEAT_SECONDS="${WORKER_HEARTBEAT_SECONDS:-5}"
export GIT_COMMIT_SHA WORKER_HEARTBEAT_SECONDS

SENTINEL_SCHEMA="compose_smoke"

compose_args=(-p "$PROJECT" -f compose.yaml)
if [[ -n "${COMPOSE_SMOKE_FILES:-}" ]]; then
  IFS=':' read -r -a extra_files <<< "$COMPOSE_SMOKE_FILES"
  for file in "${extra_files[@]}"; do
    [[ -n "$file" ]] && compose_args+=(-f "$file")
  done
fi
compose_args+=(--profile workers --profile fictional-feed)

dc() { docker compose "${compose_args[@]}" "$@"; }

SEP=$'\x1f'  # field separator of the rows below (details may contain any printable text)
results=()   # "name SEP result SEP detail" rows for the summary table
current=""

log() { printf '[compose-smoke] %s\n' "$*" >&2; }
fail() {
  log "FAIL: ${current:+${current}: }$*"
  [[ -n "${GITHUB_ACTIONS:-}" ]] && echo "::error title=compose-smoke::${current:+${current}: }$*"
  results+=("${current:-setup}${SEP}FAIL${SEP}$*")
  exit 1
}
now_ms() { date +%s%3N; }
pass() { results+=("${current}${SEP}ok${SEP}$*"); log "ok: ${current}: $*"; }

write_summary() {
  local row name result detail
  {
    echo "### Compose smoke (project \`${PROJECT}\`, commit \`${GIT_COMMIT_SHA:0:7}\`)"
    echo ""
    echo "| Check | Result | Detail |"
    echo "|---|---|---|"
    for row in "${results[@]}"; do
      IFS="$SEP" read -r name result detail <<< "$row"
      # A literal | would split the Markdown table cell.
      echo "| ${name} | ${result} | ${detail//|/\\|} |"
    done
  } > "${SUMMARY_FILE}"
  cat "${SUMMARY_FILE}" >&2
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    cat "${SUMMARY_FILE}" >> "$GITHUB_STEP_SUMMARY"
  fi
}

cleanup() {
  local rc=$?
  set +e
  if (( rc != 0 )); then
    log "dumping service state and logs (exit code ${rc})"
    dc ps --all >&2
    dc logs --no-color --timestamps >&2
  fi
  write_summary
  log "tearing down project ${PROJECT} (containers, networks, volumes)"
  dc down --volumes --remove-orphans >&2
  rm -rf "${SUMMARY_FILE}" "${tmp}"
  exit "$rc"
}

for tool in docker curl jq git; do
  command -v "$tool" >/dev/null 2>&1 || { log "error: ${tool} not found on PATH"; exit 127; }
done
docker compose version >/dev/null 2>&1 || { log "error: docker compose (v2) is required"; exit 127; }

SUMMARY_FILE="$(mktemp)"
tmp="$(mktemp -d)"
trap cleanup EXIT

# Retry a command with exponential backoff (Docker Hub rate limits and transient errors).
retry() {
  local attempts=$1 delay=5 n=1
  shift
  until "$@"; do
    if (( n >= attempts )); then
      return 1
    fi
    log "attempt ${n}/${attempts} failed; retrying in ${delay}s: $*"
    sleep "$delay"
    n=$((n + 1))
    delay=$((delay * 2))
  done
}

# Print the HTTP status of a GET (000 when the request fails); the body goes to $2.
http_status() { curl -sS -o "$2" -w '%{http_code}' --max-time 10 "$1" || echo "000"; }

# Resolve what Compose will actually run (root .env included) instead of assuming defaults.
current="resolve configuration"
dc config --format json > "$tmp/config.json" || fail "docker compose config failed"
cfg() { jq -er "$1" "$tmp/config.json"; }
API_PORT="$(cfg '.services.api.ports[0].published')" || fail "no published api port"
WEB_PORT="$(cfg '.services.web.ports[0].published')" || fail "no published web port"
PG_USER="$(cfg '.services.postgres.environment.POSTGRES_USER')" || fail "no POSTGRES_USER"
PG_DB="$(cfg '.services.postgres.environment.POSTGRES_DB')" || fail "no POSTGRES_DB"
PG_PASSWORD="$(cfg '.services.postgres.environment.POSTGRES_PASSWORD')" || fail "no POSTGRES_PASSWORD"
FEED_KEY="$(cfg '.services["fictional-feed"].environment.FICTIONAL_FEED_API_KEY')" || fail "no FICTIONAL_FEED_API_KEY"
API="http://127.0.0.1:${API_PORT}"
WEB="http://127.0.0.1:${WEB_PORT}"
pass "web :${WEB_PORT}, api :${API_PORT}, database ${PG_DB} as ${PG_USER}"

current="pull images"
t0=$(now_ms)
retry 4 dc pull --quiet postgres redis || fail "could not pull postgres/redis"
pass "$(( ($(now_ms) - t0) / 1000 ))s"

current="build images"
t0=$(now_ms)
retry 3 dc build || fail "docker compose build failed"
pass "api + web in $(( ($(now_ms) - t0) / 1000 ))s"

# The api service's HTTP harness defaults are blank (task 03.8c, ADR-015), so its settings
# load outside local. Regression: the former fictional-feed defaults (plain http) made the
# API refuse to start with APP_ENV=staging. Compose also resolves without any .env file.
current="api settings outside local"
t0=$(now_ms)
docker compose -p "$PROJECT" -f compose.yaml --env-file /dev/null config --quiet \
  || fail "docker compose config failed without .env"
docker compose -p "$PROJECT" -f compose.yaml --env-file /dev/null config --format json \
  > "$tmp/config-no-env.json" || fail "docker compose config failed without .env"
got="$(jq -r '.services.api.environment | [.INGEST_HTTP_BASE_URL, .INGEST_HTTP_ALLOWED_HOSTS,
  .INGEST_HTTP_API_KEY] | map(length) | join("/")' "$tmp/config-no-env.json")"
[[ "$got" == "0/0/0" ]] || fail "the api service has INGEST_HTTP_* defaults (lengths ${got})"
dc run --rm --no-deps -T -e APP_ENV=staging api python -c 'from futverso.core.config import Settings
s = Settings()
assert (s.APP_ENV, s.INGEST_HTTP_BASE_URL, s.INGEST_HTTP_API_KEY) == ("staging", None, None)' \
  > "$tmp/settings-staging.log" 2>&1 || fail "settings refused: $(tail -c 300 "$tmp/settings-staging.log")"
pass "blank defaults with and without .env; APP_ENV=staging settings load in $(( ($(now_ms) - t0) / 1000 ))s"

current="stack up --wait"
t0=$(now_ms)
dc up --detach --wait --wait-timeout 180 || fail "services did not become healthy"
pass "all services healthy in $(( ($(now_ms) - t0) / 1000 ))s"

current="web homepage"
code="$(http_status "${WEB}/" "$tmp/home.html")"
[[ "$code" == "200" ]] || fail "GET / returned ${code}"
grep -q 'lang="pt-BR"' "$tmp/home.html" || fail 'homepage has no lang="pt-BR"'
pass "GET / 200, lang=pt-BR"

current="readiness via web proxy"
code=""
for _ in $(seq 1 10); do
  code="$(http_status "${WEB}/api/health/ready" "$tmp/ready.json")"
  [[ "$code" == "200" ]] && break
  sleep 1
done
[[ "$code" == "200" ]] || fail "GET /api/health/ready returned ${code}: $(head -c 300 "$tmp/ready.json")"
[[ "$(jq -r .status "$tmp/ready.json")" == "ready" ]] || fail "unexpected body $(cat "$tmp/ready.json")"
pass 'GET /api/health/ready 200 {"status":"ready"}'

current="api liveness"
code="$(http_status "${API}/health/live" "$tmp/live.json")"
[[ "$code" == "200" ]] || fail "GET ${API}/health/live returned ${code}"
pass "GET /health/live 200"

current="version commit"
code="$(http_status "${WEB}/api/v1/version" "$tmp/version.json")"
[[ "$code" == "200" ]] || fail "GET /api/v1/version returned ${code}"
commit="$(jq -r .commit "$tmp/version.json")"
[[ "$commit" == "$GIT_COMMIT_SHA" ]] || fail "commit '${commit}' != expected '${GIT_COMMIT_SHA}'"
pass "commit ${commit:0:7} matches"

current="migrations at head"
db_rev="$(dc exec -T postgres psql -U "$PG_USER" -d "$PG_DB" -v ON_ERROR_STOP=1 -tAc \
  'select version_num from alembic_version' | tr -d '[:space:]')" || fail "could not read alembic_version"
head_rev="$(dc exec -T api alembic heads | awk 'NR==1 {print $1}')" || fail "alembic heads failed"
[[ -n "$db_rev" && "$db_rev" == "$head_rev" ]] || fail "database at '${db_rev}', head is '${head_rev}'"
pass "alembic_version ${db_rev} = head"

worker_smoke() {
  dc exec -T worker python -m futverso.cli.worker_smoke --timeout "$1" > "$tmp/ping.json"
}

current="worker ping"
worker_smoke 60 || fail "futverso.system.ping did not complete"
pass "round trip $(jq -r .round_trip_ms "$tmp/ping.json") ms"

current="beat heartbeat"
t0=$(now_ms)
found=""
for _ in $(seq 1 60); do
  if grep -q '"worker heartbeat"' < <(dc logs --no-color worker 2>/dev/null); then
    found=1
    break
  fi
  sleep 1
done
[[ -n "$found" ]] || fail "no \"worker heartbeat\" log line within 60s (interval ${WORKER_HEARTBEAT_SECONDS}s)"
pass "heartbeat logged after $(( ($(now_ms) - t0) / 1000 ))s (interval ${WORKER_HEARTBEAT_SECONDS}s)"

# Short Redis outage (well under the worker healthcheck budget): the API must stay ready
# because it does not depend on Redis (ADR-005), and the worker must reconnect afterwards.
current="redis outage"
dc stop redis >/dev/null 2>&1 || fail "could not stop redis"
sleep 3
code_web="$(http_status "${WEB}/api/health/ready" "$tmp/ready-outage.json")"
code_api="$(http_status "${API}/health/ready" "$tmp/ready-outage-api.json")"
dc start redis >/dev/null 2>&1 || fail "could not start redis"
[[ "$code_web" == "200" && "$code_api" == "200" ]] \
  || fail "readiness during the outage: web proxy ${code_web}, api ${code_api} (expected 200)"
dc up --detach --wait --wait-timeout 60 redis >/dev/null 2>&1 || fail "redis did not become healthy again"
t0=$(now_ms)
worker_smoke 90 || fail "worker did not process a ping after redis came back"
pass "ready 200 during outage; ping ok $(( ($(now_ms) - t0) / 1000 ))s after restart"

# Data survives `down` (without -v) and `up` again.
current="persistence across restart"
token="smoke-$(date +%s)-$$"
dc exec -T postgres psql -U "$PG_USER" -d "$PG_DB" -v ON_ERROR_STOP=1 -q \
  -c "create schema if not exists ${SENTINEL_SCHEMA}" \
  -c "create table ${SENTINEL_SCHEMA}.sentinel (token text primary key)" \
  -c "insert into ${SENTINEL_SCHEMA}.sentinel values ('${token}')" >/dev/null \
  || fail "could not write the sentinel row"
t0=$(now_ms)
dc down >/dev/null 2>&1 || fail "docker compose down failed"
dc up --detach --wait --wait-timeout 180 >/dev/null 2>&1 || fail "stack did not come back healthy"
restart_s=$(( ($(now_ms) - t0) / 1000 ))
got="$(dc exec -T postgres psql -U "$PG_USER" -d "$PG_DB" -v ON_ERROR_STOP=1 -tAc \
  "select token from ${SENTINEL_SCHEMA}.sentinel" | tr -d '[:space:]')" || fail "sentinel table missing after restart"
dc exec -T postgres psql -U "$PG_USER" -d "$PG_DB" -v ON_ERROR_STOP=1 -q \
  -c "drop schema ${SENTINEL_SCHEMA} cascade" >/dev/null || fail "could not drop the sentinel schema"
[[ "$got" == "$token" ]] || fail "sentinel row lost after down/up (got '${got}')"
pass "sentinel row kept across down/up (${restart_s}s); schema dropped"

# Demo seed (ADR-021): fictional data loaded through the admin CLI inside the api container,
# read back through the web proxy, then a second run that must publish nothing.
seed_demo() { dc exec -T api python -m futverso.cli.admin seed-demo > "$tmp/$1"; }

current="demo seed"
t0=$(now_ms)
seed_demo seed.json || fail "seed-demo failed: $(head -c 300 "$tmp/seed.json")"
releases="$(jq -r '.result.releases | length' "$tmp/seed.json")"
[[ "$releases" == "12" ]] || fail "expected 12 releases, got ${releases}"
pass "12 releases in $(( ($(now_ms) - t0) / 1000 ))s"

current="matches via web proxy"
code="$(http_status "${WEB}/api/v1/matches?limit=5" "$tmp/matches.json")"
[[ "$code" == "200" ]] || fail "GET /api/v1/matches returned ${code}"
count="$(jq -r '.items | length' "$tmp/matches.json")"
[[ "$count" == "5" ]] || fail "expected 5 matches, got ${count}"
version="$(jq -r '.meta.dataset_version' "$tmp/matches.json")"
[[ "$version" == "12" ]] || fail "expected dataset_version 12, got ${version}"
pass "GET /api/v1/matches?limit=5 200, 5 items, dataset_version 12"

current="demo seed idempotent"
t0=$(now_ms)
seed_demo seed-again.json || fail "second seed-demo failed"
again="$(jq -r '.result.releases | length' "$tmp/seed-again.json")"
[[ "$again" == "0" ]] || fail "second run published ${again} releases"
pass "second run: 0 releases in $(( ($(now_ms) - t0) / 1000 ))s"

# Coverage (ADR-026): the read-only report of each seeded season, through the admin CLI.
coverage() {
  dc exec -T api python -m futverso.cli.admin coverage show --season "liga-ficticia-demo/$1"
}
summary='[.result.status, .result.ready_for_certification, (.result.reasons | map(.code) | join(",")),
  .result.features.fixtures.observed_count, .result.features.fixtures.expected_count,
  .result.features.scores.observed_count] | map(tostring) | join("/")'

current="coverage 2031"
t0=$(now_ms)
coverage 2031 > "$tmp/coverage-2031.json" || fail "coverage show failed: $(head -c 300 "$tmp/coverage-2031.json")"
got="$(jq -r "$summary" "$tmp/coverage-2031.json")"
[[ "$got" == "partial/true/NOT_CERTIFIED/380/380/380" ]] || fail "unexpected ${got}"
pass "${got} in $(( $(now_ms) - t0 )) ms"

current="coverage 2032"
t0=$(now_ms)
coverage 2032 > "$tmp/coverage-2032.json" || fail "coverage show failed"
got="$(jq -r "$summary" "$tmp/coverage-2032.json")/$(jq -r \
  '[.result.stages[].fixtures.observed_count] | map(tostring) | join("+")' "$tmp/coverage-2032.json")"
[[ "$got" == "partial/true/NOT_CERTIFIED/554/554/554/552+2" ]] || fail "unexpected ${got}"
pass "${got} in $(( $(now_ms) - t0 )) ms"

current="coverage unknown season"
if coverage 1999 > "$tmp/coverage-1999.json" 2>/dev/null; then fail "season 1999 was found"; fi
[[ "$(jq -r .error.code "$tmp/coverage-1999.json")" == "UNKNOWN_SEASON" ]] || fail "expected UNKNOWN_SEASON"
pass "exit 1, UNKNOWN_SEASON"

# Certification and the public coverage API (ADR-026, task 03.5b).
certify() {
  dc exec -T api python -m futverso.cli.admin coverage certify --season "liga-ficticia-demo/$1" \
    --expect-report "$2" --note "Checked by the compose smoke test" --actor smoke:coverage
}

current="sources via web proxy"
code="$(http_status "${WEB}/api/v1/sources" "$tmp/sources.json")"
[[ "$code" == "200" ]] || fail "GET /api/v1/sources returned ${code}"
got="$(jq -r '[.items[].slug] | join(",")' "$tmp/sources.json")"
[[ "$got" == "futverso-demo" ]] || fail "expected futverso-demo, got ${got}"
pass "GET /api/v1/sources 200: ${got}"

current="certify 2031"
t0=$(now_ms)
checksum_2031="$(jq -r .result.report_checksum "$tmp/coverage-2031.json")"
certify 2031 "$checksum_2031" > "$tmp/certify-2031.json" \
  || fail "certify failed: $(head -c 300 "$tmp/certify-2031.json")"
got="$(jq -r '.result | [.recorded, .status, .certification.state] | map(tostring) | join("/")' \
  "$tmp/certify-2031.json")"
[[ "$got" == "true/complete/certified" ]] || fail "unexpected ${got}"
season_2031="$(jq -r .result.season_id "$tmp/certify-2031.json")"
code="$(http_status "${WEB}/api/v1/seasons/${season_2031}/coverage" "$tmp/api-coverage-2031.json")"
[[ "$code" == "200" ]] || fail "GET 2031 coverage returned ${code}"
got="$(jq -r '[.data.status, .data.certification.state, (.data.reasons | length),
  .meta.dataset_version, (.data.sources[0].attribution != null)] | map(tostring) | join("/")' \
  "$tmp/api-coverage-2031.json")"
[[ "$got" == "complete/certified/0/12/true" ]] || fail "unexpected API coverage ${got}"
if grep -q '"report_checksum"\|"actor"\|"ingestion"' "$tmp/api-coverage-2031.json"; then
  fail "the public coverage exposes a private field"
fi
certify 2031 "$checksum_2031" > "$tmp/certify-again.json" || fail "second certify failed"
[[ "$(jq -r .result.already_certified "$tmp/certify-again.json")" == "true" ]] \
  || fail "expected already_certified"
pass "recorded, API ${got}; second run already_certified in $(( ($(now_ms) - t0) / 1000 ))s"

# Ingestion (ADR-023): the packaged fictional feed (6 rows of the seeded 2032 season),
# staged and reconciled through the admin CLI. Its season, stage and round are not mapped,
# so all 6 records stay quarantined with one issue each; a second sync stages nothing.
ingest() { dc exec -T api python -m futverso.cli.admin ingest "$@"; }
feed_scope=(--source futverso-demo --season-ref 2032)

current="ingest sync"
t0=$(now_ms)
ingest sync futverso-demo-feed-2032.csv "${feed_scope[@]}" --actor smoke:ingest \
  > "$tmp/ingest.json" || fail "ingest sync failed: $(head -c 300 "$tmp/ingest.json")"
got="$(jq -r '[.result.run.status, .result.run.records_staged,
  .result.reconciliation.outcomes.unresolved] | join("/")' "$tmp/ingest.json")"
[[ "$got" == "succeeded/6/6" ]] || fail "expected succeeded/6/6 (status/staged/unresolved), got ${got}"
pass "6 staged, 6 unresolved in $(( ($(now_ms) - t0) / 1000 ))s"

current="ingest report"
ingest report "${feed_scope[@]}" > "$tmp/ingest-report.json" || fail "ingest report failed"
open="$(jq -r '.result.issues.open_by_code.UNRESOLVED_REFERENCES' "$tmp/ingest-report.json")"
[[ "$open" == "6" ]] || fail "expected 6 open UNRESOLVED_REFERENCES issues, got ${open}"
linked="$(jq -c '.result.coverage' "$tmp/ingest-report.json")"
[[ "$linked" == "[]" ]] || fail "an unmapped scope reported coverage ${linked}"
pass "6 open UNRESOLVED_REFERENCES issues, coverage []"

current="ingest sync idempotent"
ingest sync futverso-demo-feed-2032.csv "${feed_scope[@]}" --actor smoke:ingest \
  > "$tmp/ingest-again.json" || fail "second ingest sync failed"
got="$(jq -r '[.result.run.records_staged, .result.run.records_unchanged] | join("/")' \
  "$tmp/ingest-again.json")"
[[ "$got" == "0/6" ]] || fail "expected 0 staged and 6 unchanged, got ${got}"
pass "second sync: 0 staged, 6 unchanged"

current="ingest file outside the feed directory"
if ingest sync /etc/hostname "${feed_scope[@]}" --actor smoke:ingest > "$tmp/refused.json" 2>&1; then
  fail "a file outside the feed directory was accepted"
fi
grep -q '"FILE_NOT_ALLOWED"' "$tmp/refused.json" || fail "expected FILE_NOT_ALLOWED"
! grep -q hostname "$tmp/refused.json" || fail "the refused path was printed"
pass "FILE_NOT_ALLOWED, path not printed"

# Approval and source refs (ADR-024, ADR-025): the packaged 2033 feed fills the seeded,
# structure-only 2033 season. Map its season, stage and round (the clubs come from the
# seed), reconcile, preview, approve pinned to the preview, then read the matches with
# source_refs through the web proxy. A second approval is a no-op.
scope_2033=(--source futverso-demo --season-ref 2033)
key_2033=liga-ficticia-demo/2033

current="2033 feed sync"
t0=$(now_ms)
ingest sync futverso-demo-feed-2033.csv "${scope_2033[@]}" --actor smoke:ingest \
  > "$tmp/sync-2033.json" || fail "2033 sync failed: $(head -c 300 "$tmp/sync-2033.json")"
got="$(jq -r '[.result.run.status, .result.run.records_staged,
  .result.reconciliation.outcomes.unresolved] | join("/")' "$tmp/sync-2033.json")"
[[ "$got" == "succeeded/10/10" ]] || fail "expected succeeded/10/10, got ${got}"
pass "10 staged, 10 unresolved in $(( ($(now_ms) - t0) / 1000 ))s"

current="2033 mappings"
t0=$(now_ms)
map() { dc exec -T api python -m futverso.cli.admin "$@" --source futverso-demo --confirm \
  --actor smoke:ingest; }
map map-season --external-id "$key_2033" --season "$key_2033" > "$tmp/map.json" \
  || fail "map-season failed: $(head -c 300 "$tmp/map.json")"
map map-stage --external-id "$key_2033/pontos-corridos" --season "$key_2033" \
  --stage pontos-corridos > "$tmp/map.json" || fail "map-stage failed: $(head -c 300 "$tmp/map.json")"
map map-round --external-id "$key_2033/pontos-corridos/r01" --season "$key_2033" \
  --stage pontos-corridos --round 1 > "$tmp/map.json" \
  || fail "map-round failed: $(head -c 300 "$tmp/map.json")"
pass "season, stage and round confirmed in $(( ($(now_ms) - t0) / 1000 ))s"

current="2033 reconcile"
ingest reconcile "${scope_2033[@]}" --actor smoke:ingest > "$tmp/reconcile-2033.json" \
  || fail "reconcile failed: $(head -c 300 "$tmp/reconcile-2033.json")"
new="$(jq -r '.result.reconciliation.outcomes.new' "$tmp/reconcile-2033.json")"
[[ "$new" == "10" ]] || fail "expected 10 new, got ${new}"
pass "10 new"

current="2033 approve dry run"
ingest approve "${scope_2033[@]}" --actor smoke:ingest --dry-run > "$tmp/preview.json" \
  || fail "dry-run approve failed: $(head -c 300 "$tmp/preview.json")"
new="$(jq -r '.result.plan.new' "$tmp/preview.json")"
[[ "$new" == "10" ]] || fail "expected plan.new 10, got ${new}"
checksum="$(jq -r '.result.plan.checksum' "$tmp/preview.json")"
code="$(http_status "${WEB}/api/v1/matches?limit=1" "$tmp/before.json")"
[[ "$code" == "200" ]] || fail "GET /api/v1/matches returned ${code}"
version="$(jq -r '.meta.dataset_version' "$tmp/before.json")"
[[ "$version" == "12" ]] || fail "the dry run moved dataset_version to ${version}"
pass "plan.new 10, dataset_version still 12"

current="2033 approve"
t0=$(now_ms)
ingest approve "${scope_2033[@]}" --actor smoke:ingest --expect-plan "$checksum" \
  > "$tmp/approve.json" || fail "approve failed: $(head -c 300 "$tmp/approve.json")"
got="$(jq -r '.result | [.release.dataset_version, .release.revisions_written,
  .mappings_confirmed, .records_published, ([.seasons[].structure_issues[]] | length)]
  | join("/")' "$tmp/approve.json")"
[[ "$got" == "13/10/10/10/0" ]] || fail "expected 13/10/10/10/0, got ${got}"
season_2033="$(jq -r '.result.seasons[0].season_id' "$tmp/approve.json")"
status="$(jq -r '.result.seasons[0].coverage.status' "$tmp/approve.json")"
[[ "$status" == "partial" ]] || fail "expected seasons[0].coverage.status partial, got ${status}"
pass "release 13: 10 revisions, 10 mappings, 10 published, coverage partial in $(( ($(now_ms) - t0) / 1000 ))s"

current="coverage 2033"
t0=$(now_ms)
coverage 2033 > "$tmp/coverage-2033.json" || fail "coverage show failed"
got="$(jq -r "$summary" "$tmp/coverage-2033.json")/$(jq -r \
  '[.result.reasons[] | select(.severity == "blocking")] | length' "$tmp/coverage-2033.json")"
expected="partial/false/SEASON_NOT_COMPLETED,FIXTURES_INCOMPLETE,SCORES_INCOMPLETE,NOT_CERTIFIED/10/380/0/0"
[[ "$got" == "$expected" ]] || fail "unexpected ${got}"
pass "${got} in $(( $(now_ms) - t0 )) ms"

current="certify 2033 refused"
checksum_2033="$(jq -r .result.report_checksum "$tmp/coverage-2033.json")"
if certify 2033 "$checksum_2033" > "$tmp/certify-2033.json"; then fail "2033 was certified"; fi
[[ "$(jq -r .error.code "$tmp/certify-2033.json")" == "COVERAGE_NOT_CERTIFIABLE" ]] \
  || fail "expected COVERAGE_NOT_CERTIFIABLE: $(head -c 300 "$tmp/certify-2033.json")"
code="$(http_status "${WEB}/api/v1/seasons/${season_2033}/coverage" "$tmp/api-coverage-2033.json")"
[[ "$code" == "200" ]] || fail "GET 2033 coverage returned ${code}"
got="$(jq -r '[.data.status, .data.certification.state, .data.features.fixtures.observed_count,
  .data.features.fixtures.expected_count, .meta.dataset_version] | map(tostring) | join("/")' \
  "$tmp/api-coverage-2033.json")"
[[ "$got" == "partial/none/10/380/13" ]] || fail "unexpected API coverage ${got}"
pass "exit 1, COVERAGE_NOT_CERTIFIABLE; API ${got}"

current="2033 ingest report coverage"
ingest report "${scope_2033[@]}" > "$tmp/report-2033.json" || fail "ingest report failed"
got="$(jq -r '.result.coverage | [length, .[0].status, .[0].season_id] | map(tostring) | join("/")' \
  "$tmp/report-2033.json")"
[[ "$got" == "1/partial/${season_2033}" ]] || fail "unexpected ${got}"
pass "coverage[0].status partial"

current="2033 matches with source refs"
code="$(http_status "${WEB}/api/v1/matches?season_id=${season_2033}&limit=100" "$tmp/m2033.json")"
[[ "$code" == "200" ]] || fail "GET 2033 matches returned ${code}"
got="$(jq -r '[(.items | length), .meta.dataset_version,
  ([.items[] | select(.revision.version == 1 and (.source_refs | length) == 1
    and .source_refs[0].source == "futverso-demo" and .source_refs[0].version == 1
    and (.source_refs[0].external_id | startswith("demo-feed-2033-")))] | length)]
  | join("/")' "$tmp/m2033.json")"
[[ "$got" == "10/13/10" ]] || fail "expected 10/13/10 (items/version/with refs), got ${got}"
pass "10 matches, dataset_version 13, each with one futverso-demo ref"

current="2033 approve again"
ingest approve "${scope_2033[@]}" --actor smoke:ingest > "$tmp/approve-again.json" \
  || fail "second approve failed: $(head -c 300 "$tmp/approve-again.json")"
[[ "$(jq -r '.result.no_op' "$tmp/approve-again.json")" == "true" ]] || fail "expected no_op"
pass "no_op"

current="seeded match without refs"
seeded="$(jq -r '.items[0].id' "$tmp/matches.json")"
code="$(http_status "${WEB}/api/v1/matches/${seeded}" "$tmp/seeded.json")"
[[ "$code" == "200" ]] || fail "GET a seeded match returned ${code}"
[[ "$(jq -c '.source_refs' "$tmp/seeded.json")" == "[]" ]] || fail "a seeded match has refs"
pass "source_refs []"

# Scheduled ingestion (ADR-027): the schedule is off by default, so beat has only the
# heartbeat; the job is triggered through the broker and runs on the worker. The 2032 scope
# was staged above, so the worker's run stages nothing (idempotent) and publishes nothing.
current="ingestion schedule off by default"
entries="$(dc exec -T beat python -c 'from futverso.workers.celery_app import app
print(",".join(sorted(app.conf.beat_schedule)))' | tr -d '[:space:]')" || fail "could not read the beat schedule"
[[ "$entries" == "system-heartbeat" ]] || fail "expected only system-heartbeat, got ${entries}"
pass "beat schedule: ${entries}"

ingest_job() { dc exec -T worker python -m futverso.cli.ingest_job --season-ref 2032 \
  --file futverso-demo-feed-2032.csv --timeout 120 "$@"; }

current="ingestion job on the worker"
t0=$(now_ms)
ingest_job --source futverso-demo > "$tmp/job.json" || fail "ingest_job failed: $(head -c 300 "$tmp/job.json")"
got="$(jq -r '[.status, .attempts, .run.status, .run.records_staged, .run.records_unchanged,
  .reconciliation.outcomes.unresolved] | map(tostring) | join("/")' "$tmp/job.json")"
[[ "$got" == "succeeded/1/succeeded/0/6/6" ]] || fail "expected succeeded/1/succeeded/0/6/6, got ${got}"
job_id="$(jq -r .job_id "$tmp/job.json")"
grep -q "\"ingestion job finished\".*\"job_id\": \"${job_id}\"" < <(dc logs --no-color worker 2>/dev/null) \
  || fail "no \"ingestion job finished\" log line for job ${job_id}"
pass "${got} in $(( ($(now_ms) - t0) / 1000 ))s, logged"

current="ingestion job report"
ingest report "${feed_scope[@]}" > "$tmp/job-report.json" || fail "ingest report failed"
got="$(jq -r '[.result.jobs[0].job_id, .result.jobs[0].status, .result.run.created_by] | join("/")' \
  "$tmp/job-report.json")"
[[ "$got" == "${job_id}/succeeded/worker:ingest-schedule" ]] || fail "unexpected ${got}"
pass "jobs[0] succeeded, run created_by worker:ingest-schedule"

current="ingestion job never publishes"
code="$(http_status "${WEB}/api/v1/matches?limit=1" "$tmp/after-job.json")"
[[ "$code" == "200" ]] || fail "GET /api/v1/matches returned ${code}"
version="$(jq -r '.meta.dataset_version' "$tmp/after-job.json")"
[[ "$version" == "13" ]] || fail "the job moved dataset_version to ${version}"
pass "dataset_version still 13"

current="ingestion job dead letter"
t0=$(now_ms)
if ingest_job --source no-such-source > "$tmp/dead.json"; then fail "an unknown source succeeded"; fi
got="$(jq -r '[.status, .error_code, .attempts] | map(tostring) | join("/")' "$tmp/dead.json")"
[[ "$got" == "dead/UNKNOWN_SOURCE/1" ]] || fail "expected dead/UNKNOWN_SOURCE/1, got ${got}"
grep -q '"ingestion job dead-lettered"' < <(dc logs --no-color worker 2>/dev/null) \
  || fail "no \"ingestion job dead-lettered\" log line"
pass "exit 1, ${got} in $(( ($(now_ms) - t0) / 1000 ))s, logged"

# Backfill over HTTP (ADR-028): the api container walks the seasons of the fictional feed
# service (feed.futverso.example, on the Compose network only). Both scopes were staged
# above (2033 also published), and the HTTP rows are checksum-identical to the CSV ones, so
# nothing is staged. After the job steps: their report reads the scope's latest run.
# The api service has no INGEST_HTTP_* defaults: each command gets the fictional feed's
# values (the key through the environment, never on the command line).
backfill_args=(ingest backfill --source futverso-demo --http --competition-ref liga-ficticia-demo
  --actor smoke:backfill)
feed_env=(-e INGEST_HTTP_BASE_URL=http://feed.futverso.example:8080/v1
  -e INGEST_HTTP_ALLOWED_HOSTS=feed.futverso.example -e INGEST_HTTP_MIN_INTERVAL_SECONDS=0)
backfill() {
  INGEST_HTTP_API_KEY="$FEED_KEY" dc exec -T "${feed_env[@]}" -e INGEST_HTTP_API_KEY api \
    python -m futverso.cli.admin "${backfill_args[@]}" "$@"
}
seasons='([.result.seasons[] | [.season_ref, .action, (.run.records_staged // "-"),
  (.run.records_unchanged // "-")] | map(tostring) | join("/")] | join(","))'

current="backfill dry run"
t0=$(now_ms)
backfill --dry-run > "$tmp/backfill-dry.json" \
  || fail "dry-run backfill failed: $(head -c 300 "$tmp/backfill-dry.json")"
got="$(jq -r "[.dry_run, .result.complete, ${seasons}] | map(tostring) | join(\" \")" \
  "$tmp/backfill-dry.json")"
[[ "$got" == "true true 2032/synced/0/6,2033/synced/0/10" ]] || fail "unexpected ${got}"
pass "${got} in $(( ($(now_ms) - t0) / 1000 ))s"

current="backfill over http"
t0=$(now_ms)
backfill > "$tmp/backfill.json" || fail "backfill failed: $(head -c 300 "$tmp/backfill.json")"
got="$(jq -r "[.result.provider, .result.complete, ${seasons}] | map(tostring) | join(\" \")" \
  "$tmp/backfill.json")"
[[ "$got" == "http true 2032/synced/0/6,2033/synced/0/10" ]] || fail "unexpected ${got}"
pass "${got}, $(jq -r .result.requests "$tmp/backfill.json") requests in $(( ($(now_ms) - t0) / 1000 ))s"

current="backfill resume"
t0=$(now_ms)
backfill --resume > "$tmp/backfill-resume.json" \
  || fail "resumed backfill failed: $(head -c 300 "$tmp/backfill-resume.json")"
got="$(jq -r "[.result.requests, ${seasons}] | map(tostring) | join(\" \")" \
  "$tmp/backfill-resume.json")"
[[ "$got" == "1 2032/skipped/-/-,2033/skipped/-/-" ]] || fail "unexpected ${got}"
pass "${got} in $(( ($(now_ms) - t0) / 1000 ))s"

current="backfill unauthorized"
t0=$(now_ms)
if dc exec -T "${feed_env[@]}" -e INGEST_HTTP_API_KEY=wrong-key api python -m futverso.cli.admin \
  "${backfill_args[@]}" > "$tmp/backfill-401.json" 2> "$tmp/backfill-401.err"; then
  fail "a wrong key was accepted"
fi
got="$(jq -r '[.error.code, .provider_code, .retryable, .requests] | map(tostring) | join("/")' \
  "$tmp/backfill-401.json")" || fail "no JSON output: $(head -c 300 "$tmp/backfill-401.json")"
[[ "$got" == "SOURCE_ERROR/SOURCE_UNAUTHORIZED/false/1" ]] || fail "unexpected ${got}"
! grep -qF -e wrong-key -e feed.futverso.example "$tmp/backfill-401.json" "$tmp/backfill-401.err" \
  || fail "the key or the feed host was printed"
pass "exit 1, ${got} in $(( ($(now_ms) - t0) / 1000 ))s; no key or host printed"

current="backfill without the feed settings"
if dc exec -T api python -m futverso.cli.admin "${backfill_args[@]}" > "$tmp/backfill-off.json"; then
  fail "a backfill ran without INGEST_HTTP_* settings"
fi
got="$(jq -r .error.code "$tmp/backfill-off.json")"
[[ "$got" == "HTTP_NOT_CONFIGURED" ]] || fail "expected HTTP_NOT_CONFIGURED, got ${got}"
pass "exit 1, ${got}"

current="backfill never publishes"
code="$(http_status "${WEB}/api/v1/matches?limit=1" "$tmp/after-backfill.json")"
[[ "$code" == "200" ]] || fail "GET /api/v1/matches returned ${code}"
version="$(jq -r '.meta.dataset_version' "$tmp/after-backfill.json")"
[[ "$version" == "13" ]] || fail "the backfill moved dataset_version to ${version}"
pass "dataset_version still 13"

# Source admin (ADR-030): review, register, a purge dry run, then a season takedown of the
# synthetic demo source read through the web proxy, and its reinstatement. Nothing is real.
source_cmd() { dc exec -T api python -m futverso.cli.admin source "$@"; }
season_2033="$(dc exec -T api python -m futverso.cli.admin coverage show \
  --season liga-ficticia-demo/2033 | jq -r .result.season.id)"
states() {
  http_status "${WEB}/api/v1/matches?season_id=${season_2033}&limit=100$1" "$tmp/states.json" \
    > /dev/null
  jq -r '[.items | length, (map(.result_state) | unique | join("+"))] | map(tostring)
    | join("/")' "$tmp/states.json"
}

current="source show"
source_cmd show --source futverso-demo > "$tmp/source-show.json" || fail "source show failed"
got="$(jq -r '[.result.licence_status, (.result.withholds | length)] | map(tostring)
  | join("/")' "$tmp/source-show.json")"
[[ "$got" == "approved/0" ]] || fail "unexpected ${got}"
pass "${got}"

current="source register and review"
t0=$(now_ms)
source_cmd register --slug smoke-real-source --name "Smoke source" --kind dataset \
  --actor smoke:source > "$tmp/register.json" || fail "register failed: $(head -c 300 "$tmp/register.json")"
source_cmd review --source smoke-real-source --status approved --uses storage,display \
  --terms-url https://smoke.futverso.example/terms --note "Smoke review" \
  --reviewed-on 2026-12-25 --actor smoke:source > "$tmp/review.json" \
  || fail "review failed: $(head -c 300 "$tmp/review.json")"
got="$(jq -r .result.licence_status "$tmp/register.json")/$(jq -r \
  '[.result.licence_status, (.result.uses | join("+"))] | join("/")' "$tmp/review.json")"
[[ "$got" == "pending/approved/storage+display" ]] || fail "unexpected ${got}"
pass "${got} in $(( ($(now_ms) - t0) / 1000 ))s"

current="source purge dry run"
before="$(date -u +%Y-%m-%dT%H:%M:%S+00:00)"
for run in 1 2; do
  source_cmd purge --source futverso-demo --before "$before" --staged --actor smoke:source \
    --dry-run > "$tmp/purge-${run}.json" || fail "purge failed: $(head -c 300 "$tmp/purge-${run}.json")"
done
got="$(jq -r '[.dry_run, .result.staged_purged, .result.raw_purged] | map(tostring)
  | join("/")' "$tmp/purge-1.json")"
[[ "$got" == "true/"*"/null" && "$(jq -r .result.staged_purged "$tmp/purge-1.json")" -gt 0 ]] \
  || fail "unexpected ${got}"
cmp -s "$tmp/purge-1.json" "$tmp/purge-2.json" || fail "the dry run kept something"
pass "${got}; a second dry run purges the same records"

current="source takedown"
t0=$(now_ms)
available="$(states "")"
[[ "$available" == *"/available" && "$available" != "0/"* ]] || fail "unexpected ${available}"
source_cmd takedown --source futverso-demo --season liga-ficticia-demo/2033 --reason smoke \
  --actor smoke:source > "$tmp/takedown.json" || fail "takedown failed: $(head -c 300 "$tmp/takedown.json")"
withdrawn="$(states "")"
[[ "$withdrawn" == "${available%%/*}/withdrawn" ]] || fail "unexpected ${withdrawn}"
[[ "$(jq '[.items[] | .status, .score, .extra_time, .penalties | select(. != null)] | length' \
  "$tmp/states.json")" == "0" ]] || fail "a withheld status or score leaked"
filtered="$(states "&status=finished")"
[[ "$filtered" == "0/" ]] || fail "a withheld match matched ?status=: ${filtered}"
pass "${available} -> ${withdrawn}; ?status=finished ${filtered} in $(( ($(now_ms) - t0) / 1000 ))s"

current="source reinstate"
source_cmd reinstate --source futverso-demo --season liga-ficticia-demo/2033 --reason smoke \
  --actor smoke:source > "$tmp/reinstate.json" || fail "reinstate failed"
got="$(states "")"
[[ "$got" == "$available" ]] || fail "unexpected ${got}"
http_status "${WEB}/api/v1/matches?limit=1" "$tmp/after-takedown.json" > /dev/null
[[ "$(jq -r .meta.dataset_version "$tmp/after-takedown.json")" == "13" ]] \
  || fail "a takedown moved dataset_version"
pass "${got}; dataset_version still 13"

# The real source (ADR-031) is refused before any connection while it is unregistered, then
# while it is registered but pending. Throwaway smoke database only: it is never approved,
# nothing is fetched, and the host never appears in the output or the logs.
real_args=(ingest backfill --source openfootball-football-json --http
  --pin 0000000000000000000000000000000000000000 --season-ref 2025/br.1 --actor smoke:of)
real_backfill() {
  dc exec -T api python -m futverso.cli.admin "${real_args[@]}" > "$tmp/$1.json" 2>> "$tmp/real.err"
}

current="real source unregistered"
t0=$(now_ms)
if real_backfill real-unknown; then fail "an unregistered real source was fetched"; fi
got="$(jq -r '[.error.code, (.requests // "none")] | map(tostring) | join("/")' "$tmp/real-unknown.json")"
[[ "$got" == "UNKNOWN_SOURCE/none" ]] || fail "expected UNKNOWN_SOURCE/none, got ${got}"
pass "exit 1, ${got} (code/requests) in $(( ($(now_ms) - t0) / 1000 ))s"

current="real source pending"
t0=$(now_ms)
source_cmd register --slug openfootball-football-json --name "openfootball (smoke, pending)" \
  --kind dataset --actor smoke:of > "$tmp/register-of.json" \
  || fail "register failed: $(head -c 300 "$tmp/register-of.json")"
if real_backfill real-pending; then fail "a pending real source was fetched"; fi
# `requests` is null ("none") when the source gate refuses before the fetcher is used.
got="$(jq -r '[.error.code, (.requests // "none")] | map(tostring) | join("/")' "$tmp/real-pending.json")"
[[ "$got" == "SOURCE_USAGE_NOT_PERMITTED/none" || "$got" == "SOURCE_USAGE_NOT_PERMITTED/0" ]] \
  || fail "expected SOURCE_USAGE_NOT_PERMITTED with no request, got ${got}"
pass "exit 1, ${got} (code/requests) in $(( ($(now_ms) - t0) / 1000 ))s"

# A fetch always opens an ingestion_run before its request: no run row, no request.
current="real source host never reached"
runs="$(dc exec -T postgres psql -U "$PG_USER" -d "$PG_DB" -v ON_ERROR_STOP=1 -tAc \
  "select count(*) from ingestion_run r join source s on s.id = r.source_id
   where s.slug = 'openfootball-football-json'" | tr -d '[:space:]')" || fail "could not count runs"
[[ "$runs" == "0" ]] || fail "the real source has ${runs} ingestion runs"
dc logs --no-color > "$tmp/real.log" 2>&1
if grep -qF -e raw.githubusercontent.com -e openfootball/football.json "$tmp/real.log" \
  "$tmp/real.err" "$tmp/real-unknown.json" "$tmp/real-pending.json"; then
  fail "the real host or path appears in the output or the logs"
fi
pass "0 ingestion runs; no real host or path in the command output or any service log"

current="no secrets in logs"
dc logs --no-color > "$tmp/all.log" 2>&1
if grep -qF -- "$PG_PASSWORD" "$tmp/all.log"; then
  fail "the database password appears in the service logs"
fi
if grep -qF -e "$FEED_KEY" -e wrong-key "$tmp/all.log"; then
  fail "the fictional feed key appears in the service logs"
fi
pass "database password and feed keys absent from all service logs"

current=""
log "all checks passed"
