#!/usr/bin/env bash
# Stage-2 smoke test on a REAL lab box: the laptop submits to the hub's API, the API
# starts a runner on the box with 2 shards at once, and the script proves, on real hardware:
#   - the run finishes there, every item written exactly once;
#   - no two running models ever share a GPU (read from Docker on the box while it runs).
#
# Usage:     scripts/lab/smoke.sh --env FILE --ssh USER@HOST [--gpu A10G] [--model IMAGE]
# Needs:     --env FILE with PROTOPS_API_URL (+ PROTOPS_API_KEY) of the hub's API: your login file ~/.config/protops/env after
#            `protops login` (docs/setup.md B), the box set up
#            (docs/setup.md B.1: Docker, the NVIDIA toolkit, the compose stack) and the images there
#            (protops images push runner|mock-model, --to ssh:USER@HOST without a registry).
#            No DATABASE_URL and no storage setting: this machine never touches either.
# Arguments:
#   --env FILE        which hub: NAME=value lines (your login file); the terminal's own PROTOPS_API_* are not used
#   --ssh USER@HOST   the lab box, only to read Docker there while the run goes (or PROTOPS_SSH_TARGET);
#                     PROTOPS_SSH_OPTIONS for -p/-i/-J
#   --gpu TYPE        the run's GPU (default any: whatever the box has); cpu for a CPU-only box
#   --model IMAGE     the model image (default protops-model-mock-model:latest)
# Exit code: 0 when every check passed; 1 with the failed check named.
# Logging:   every step to stderr; VERBOSE=1 also traces each command.
# Example:   scripts/lab/smoke.sh --env ~/.config/protops/env --ssh alice@lab-1 --gpu A10G
set -euo pipefail
source "$(dirname "$0")/../lib.sh"
take_env_flag "$@"; set -- "${ARGS[@]}"   # before the cd: the file is named relative to where you are
cd "$(dirname "$0")/../.."

TARGET="${PROTOPS_SSH_TARGET:-}" GPU="any" MODEL="protops-model-mock-model:latest"
usage() { awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --ssh) TARGET="$2"; shift 2 ;;
    --gpu) GPU="$2"; shift 2 ;;
    --model) MODEL="$2"; shift 2 ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; fail "unknown argument: $1" ;;
  esac
done
[ -n "$TARGET" ] || { usage >&2; fail "--ssh USER@HOST is required (or PROTOPS_SSH_TARGET)"; }
load_hub_env
protops() { PYTHONPATH="$PWD/src" pipenv --quiet run python -m protops_cli "$@"; }
# shellcheck disable=SC2086
on_box() { ssh -o BatchMode=yes ${PROTOPS_SSH_OPTIONS:-} "$TARGET" "$@"; }

step "1. the lab box answers over ssh, with Docker"
on_box 'echo "docker $(docker version --format "{{.Server.Version}}") on $(hostname)"' >&2 \
  || fail "can't run docker on $TARGET over ssh"

step "2. submit 8 sequences in 4 shards (gpu $GPU) from this laptop"
fasta="$(mktemp --suffix=.fasta)"; trap 'rm -f "$fasta"' EXIT
n=0
for seq in MKTAYIAK GGSSAAKL MVLSPADK MKVLAAGI MSTNPKPQ MAAGRRKL MQIFVKTL MSDKIIHL; do
  n=$((n + 1)); printf '>smoke_%s\n%s\n' "$n" "$seq"
done > "$fasta"
gpu_flag=(); [ "$GPU" = cpu ] || gpu_flag=(--gpu "$GPU")
run="$(protops run submit --model "$MODEL" --task score --sequences "$fasta" --shards 4 --param delay_s=3 \
       "${gpu_flag[@]}" | awk 'NR == 1 {print $1}')"
log "$run"

step "3. the API starts its runner on the box: 2 shards at once (protops runner start)"
protops runner start --run "$run" --n-parallel 2 >&2

step "4. while it runs: no two running models share a GPU (Docker on the box)"
max_seen=0
while protops run status "$run" | grep -qE '^status: +(queued|running)'; do
  # one line per running model of this run: its name and the GPU ids Docker gave it
  devices="$(on_box "docker ps -q --filter label=protops.role=model --filter label=protops.run=$run \
              | xargs -r docker inspect -f '{{.Name}} {{range .HostConfig.DeviceRequests}}{{join .DeviceIDs \",\"}}{{end}}'")"
  models="$(printf '%s\n' "$devices" | grep -c . || true)"
  [ "$models" -gt "$max_seen" ] && max_seen="$models"
  dupes="$(printf '%s\n' "$devices" | awk '{print $2}' | tr ',' '\n' | { grep . || true; } | sort | uniq -d)"
  [ -z "$dupes" ] || fail "two running models share GPU(s) $dupes:"$'\n'"$devices"
  sleep 2
done
log "up to $max_seen model(s) ran at once; no GPU was shared"

step "5. the run succeeded, every item exactly once"
protops run wait "$run" >&2 || fail "$run didn't succeed: protops run status $run"
rows="$(protops run result "$run" --format csv | tail -n +2)"
total="$(printf '%s\n' "$rows" | grep -c . || true)" unique="$(printf '%s\n' "$rows" | cut -d, -f1 | sort -u | grep -c . || true)"
[ "$total" = 8 ] && [ "$unique" = 8 ] || fail "expected 8 results for 8 inputs, each once; got $total ($unique distinct)"

step "6. the DB agrees (asked through the API): no GPU of the box was ever leased by two runners at once"
overlaps="$(PYTHONPATH=src pipenv --quiet run python scripts/lab/api_sql.py "
  SELECT count(*) FROM compute_leases a JOIN compute_leases b
    ON a.host_id = b.host_id AND a.device = b.device AND a.id < b.id AND a.runner_id <> b.runner_id
   AND a.leased_at < coalesce(b.released_at, now()) AND b.leased_at < coalesce(a.released_at, now())
   AND (a.shard_id IN (SELECT s.id FROM run_shards s JOIN runs r ON r.id = s.run_id WHERE 'RUN-' || r.handle = '$run')
     OR b.shard_id IN (SELECT s.id FROM run_shards s JOIN runs r ON r.id = s.run_id WHERE 'RUN-' || r.handle = '$run'))")"
[ "$overlaps" = 0 ] || fail "$overlaps pair(s) of overlapping leases on one GPU (compute_leases)"
log "no overlapping leases on any GPU"

step "done: $run ran on $TARGET, 8/8 written once, no GPU shared (up to $max_seen models at once; leases agree)"
