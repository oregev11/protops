#!/usr/bin/env bash
# Start protops on THIS machine in one command: Postgres + the API + the web UI, schema created, the images built.
# For your laptop (A) and for a lab box (B). It writes the settings docker compose needs into `.env` ONCE (never overwrites
# one you already have) so a new terminal needs nothing exported.
#
# Usage:     scripts/up.sh [--lab] [--gpus 0,1] [--gpu-type A10G] [--database-url URL] [--help]
#            protops up --aws [--region us-east-2]     the cloud hub in YOUR AWS account (runs scripts/cloud/apply.sh aws)
# Arguments:
#   (none)         a laptop: no API key (only this machine reaches the API)
#   --lab          a lab box: also makes an API key for your users and prints the line they run to connect
#   --gpus LIST    the GPUs on this machine, e.g. 0,1 (default: none, CPU runs only); --gpu-type names them, e.g. A10G
#   --database-url URL   use a Postgres you already run elsewhere (RDS, a lab server) instead of the local container; written to .env,
#                        e.g. postgresql+psycopg2://user:pass@db.example:5432/protops?sslmode=require. Only the API on this machine uses it
# Exit code: 0 when the API answers on :8000.
# Logging:   every step to stderr; VERBOSE=1 also traces each command.
# Example:   scripts/up.sh && bin/protops login --url http://localhost:8000
set -euo pipefail
source "$(dirname "$0")/lib.sh"
cd "$(dirname "$0")/.."

usage() { awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; }
LAB=0 GPUS="" GPU_TYPE="" DB_URL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --lab) LAB=1 ;;
    --gpus) GPUS="${2:?--gpus needs a list, e.g. 0,1}"; shift ;;
    --gpu-type) GPU_TYPE="${2:?--gpu-type needs a name, e.g. A10G}"; shift ;;
    --database-url) DB_URL="${2:?--database-url needs a URL, e.g. postgresql+psycopg2://user:pass@host:5432/protops}"; shift ;;
    --aws) fail "--aws is the cloud hub: run it as 'protops up --aws [--region R]' or scripts/cloud/apply.sh aws" ;;
    --help|-h) usage; exit 0 ;;
    *) fail "unknown argument '$1' (see --help)" ;;
  esac
  shift
done
# docker compose fills ${PROTOPS_API_KEY} from the terminal before `.env`: a key left there by a cloud login (or applied by `protops`) would
# lock the new laptop API. The hub login names are ignored here; `.env` (written below) decides.
# Same for the database: compose reads PROTOPS_API_DATABASE_URL (never the plain DATABASE_URL a test may export) from `.env` only.
unset PROTOPS_API_KEY PROTOPS_API_URL PROTOPS_API_TOKEN PROTOPS_API_DATABASE_URL PROTOPS_API_CONSOLE_DATABASE_URL
command -v docker >/dev/null || fail "docker is not installed or not on PATH"
docker info >/dev/null 2>&1 || fail "the Docker daemon is not running"

step "settings: .env"
if [ -f .env ]; then
  log ".env exists: kept as it is (delete it to start over; runs in flight need the same PROTOPS_TOKEN_SECRET)"
else
  umask 077
  {
    echo "# written by scripts/up.sh; docker compose reads it. Holds secrets: do not commit or share."
    echo "PROTOPS_TOKEN_SECRET=$(openssl rand -hex 32)"
    echo "DOCKER_GID=$(stat -c %g /var/run/docker.sock)"
    echo "RUNNER_HOST=$(hostname)"
    [ -z "$GPUS" ] || echo "RUNNER_GPUS=$GPUS"
    [ -z "$GPU_TYPE" ] || echo "RUNNER_GPU_TYPE=$GPU_TYPE"
    if [ "$LAB" = 1 ]; then
      echo "PROTOPS_API_KEY=$(openssl rand -hex 24)"
      echo "PROTOPS_RUNNER_API_URL=http://host.docker.internal:8000"
    fi
  } > .env
  log "wrote .env"
fi
# docker compose runs the API and seed containers as ${UID}:${GID}, but bash does not export UID, so compose would fall
# back to 1000 and a user with another uid could not write ./data/storage. Written to a kept .env too (older ones lack it).
for pair in "UID=$(id -u)" "GID=$(id -g)"; do
  grep -q "^${pair%%=*}=" .env || { echo "$pair" >> .env; log "wrote $pair to .env"; }
done
if [ "$LAB" = 1 ] && ! grep -q '^PROTOPS_API_KEY=.' .env; then
  fail "--lab needs an API key and .env has none (it came from a laptop run): delete .env to start over, or add PROTOPS_API_KEY=… to it"
fi
if [ -n "$DB_URL" ]; then
  case "$DB_URL" in postgresql*://*) ;; *) fail "--database-url must look like postgresql+psycopg2://user:pass@host:5432/dbname" ;; esac
  if grep -q '^PROTOPS_API_DATABASE_URL=.' .env; then
    [ "$(sed -n 's/^PROTOPS_API_DATABASE_URL=//p' .env)" = "$DB_URL" ] || fail ".env already has a different PROTOPS_API_DATABASE_URL: edit or delete it first"
  else
    # the console URL is empty on purpose: the read-only SQL console login lives on the local container only
    printf 'PROTOPS_API_DATABASE_URL=%s\nPROTOPS_API_CONSOLE_DATABASE_URL=\n' "$DB_URL" >> .env
    log "wrote PROTOPS_API_DATABASE_URL to .env"
  fi
fi
REMOTE_DB=0; grep -q '^PROTOPS_API_DATABASE_URL=.' .env && REMOTE_DB=1
mkdir -p data/storage   # made by you: if Docker creates it, root owns it and the API cannot write to it

step "building and starting $([ "$REMOTE_DB" = 1 ] && echo "the API (Postgres is remote: PROTOPS_API_DATABASE_URL in .env)" || echo "Postgres and the API")"
export GIT_SHA="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
docker compose build --build-arg GIT_SHA="$GIT_SHA" api >&2
if [ "$REMOTE_DB" = 1 ]; then docker compose up -d --no-deps api >&2; else docker compose up -d postgres api >&2; fi
step "creating / upgrading the schema"
MIGRATION_LOG="$(mktemp)"
docker compose run --rm $([ "$REMOTE_DB" = 1 ] && echo --no-deps) migrate >"$MIGRATION_LOG" 2>&1 || { cat "$MIGRATION_LOG" >&2; fail "the schema could not be created (the output is above)"; }
log "schema is at the latest version ($(grep -c 'Running upgrade' "$MIGRATION_LOG") upgrades applied)"
rm -f "$MIGRATION_LOG"
step "waiting for the API"
wait_for localhost:8000/api/health 60
log "the API answers: $(curl -s localhost:8000/api/health)"

step "connect your terminal"
if [ "$LAB" = 1 ]; then
  KEY="$(sed -n 's/^PROTOPS_API_KEY=//p' .env)"
  log "give your users this (they run it once, from their laptop; replace lab-1 with this box's name or IP):"
  log "    protops login --url http://lab-1:8000        # it asks for the key; paste:"
  log "    $KEY"
else
  log "protops login --url http://localhost:8000       # once; then build a model: protops build mock_model"
fi
