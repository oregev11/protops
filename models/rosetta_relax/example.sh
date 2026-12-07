#!/usr/bin/env bash
# A complete, isolated, verbose demo of rosetta_relax: relax a structure (default crambin, 1CRN) through the real protops stack and save the result.
#
# What it does (own docker compose project "protops-example", own Postgres; it never touches your usual stack or your `protops login`):
#   1. checks the Rosetta license is accepted (ACCEPT_ROSETTA_LICENSE=yes: academic / non-profit use only; commercial users need a license)
#   2. builds the model image if it is missing (uses ./.wheel/ when you fetched the wheel, else the slow installer)
#   3. starts the stack, submits the run, waits, prints the scores and writes relaxed.pdb
#   4. stops the stack (KEEP_STACK=1 leaves it running so you can open http://localhost:8000)
#
# Usage:    ACCEPT_ROSETTA_LICENSE=yes models/rosetta_relax/example.sh [--structure FILE] [--out DIR] [--param KEY=VALUE ...]
# Example:  ACCEPT_ROSETTA_LICENSE=yes models/rosetta_relax/example.sh --structure examples/alphafold2/1ubq.pdb --out data/rosetta_relax   # ubiquitin
#           ACCEPT_ROSETTA_LICENSE=yes models/rosetta_relax/example.sh --param constrain_to_start=false --param nstruct=2
# Needs:    docker, pipenv, port 8000 free. The first build takes ~10 min with a local wheel (models/rosetta_relax/fetch_wheel.sh .wheel).
# Exit:     0 when the run succeeded and relaxed.pdb was written.
set -euo pipefail
source "$(dirname "$0")/../../scripts/lib.sh"
cd "$(dirname "$0")/../.."

OUT="rosetta_example_out" STRUCTURE="tests/protops_catalog/fixtures/pdb_1CRN.pdb" PARAMS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --structure) STRUCTURE="${2:?--structure needs a PDB file}"; shift ;;
    --out) OUT="${2:?--out needs a folder}"; shift ;;
    --param) PARAMS+=(--param "${2:?--param needs KEY=VALUE}"); shift ;;
    --help|-h) awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; exit 0 ;;
    *) fail "unknown argument '$1' (see --help)" ;;
  esac
  shift
done

step "license"
[ "${ACCEPT_ROSETTA_LICENSE:-}" = yes ] || fail "Rosetta/PyRosetta is free only for academic and non-profit use; commercial users need a Rosetta license. If your use is covered, rerun with ACCEPT_ROSETTA_LICENSE=yes"
log "accepted by you via ACCEPT_ROSETTA_LICENSE=yes"

export COMPOSE_PROJECT_NAME=protops-example PROTOPS_API_URL=http://localhost:8000 PYTHONPATH=src
unset PROTOPS_API_KEY PROTOPS_API_TOKEN
protops() { pipenv run python -m protops_cli "$@" 2> >(grep -v '^Loading .env' >&2); }  # env vars only: your `protops login` is never read or changed
curl -sf localhost:8000/health >/dev/null 2>&1 && fail "something already answers on :8000 (your own stack?): stop it first (protops down), this demo needs its own"

cleanup() { [ "${KEEP_STACK:-}" = 1 ] && log "stack left running (KEEP_STACK=1): http://localhost:8000, stop it with COMPOSE_PROJECT_NAME=protops-example docker compose down -v" || { step "stopping the demo stack"; docker compose down -v >&2 || true; docker ps -aq --filter name=protops-runner- --filter name=protops-model- | xargs -r docker rm -f >/dev/null; }; }
trap cleanup EXIT

step "model image"
if docker image inspect protops-model-rosetta-relax:latest >/dev/null 2>&1; then
  log "protops-model-rosetta-relax:latest exists, not rebuilding"
else
  args="--build-arg ACCEPT_ROSETTA_LICENSE=yes"
  if ls .wheel/pyrosetta-*.whl >/dev/null 2>&1; then args="$args --build-context pyrosetta=.wheel"; log "building from the local wheel in .wheel/"
  else log "no .wheel/: building with the installer (slow, ~1.7 GB from a slow mirror; models/rosetta_relax/fetch_wheel.sh .wheel is faster and resumable)"; fi
  DOCKER_BUILD_ARGS="$args" scripts/build_model.sh rosetta_relax
fi

step "starting the stack (own Postgres + API on :8000)"
scripts/up.sh

step "submitting the run: relax $STRUCTURE ${PARAMS[*]:-(defaults)}"
submit="$(protops run submit --model rosetta-relax --task generate --structures "$STRUCTURE" "${PARAMS[@]}" --start-runner)"
echo "$submit" >&2
run_id="$(awk '/^RUN-/ {print $1; exit}' <<<"$submit")"
[ -n "$run_id" ] || fail "no run id in the submit output"
wait_for_run "$run_id" 600

step "results"
mkdir -p "$OUT"
protops run result "$run_id" --format csv --out "$OUT/scores.csv"
cat "$OUT/scores.csv" >&2
structure="$(awk -F, 'NR == 2 {print $4}' "$OUT/scores.csv")"
curl -sf "localhost:8000/api/v1/structures/$structure" -o "$OUT/relaxed.pdb"
log "relaxed $STRUCTURE as $structure: $(grep -c '^ATOM' "$OUT/relaxed.pdb") atoms -> $OUT/relaxed.pdb"
log "OK. Scores: $OUT/scores.csv  (rosetta_relax_total_score in REU, lower = better; rosetta_relax_rmsd_to_input in angstrom)"
