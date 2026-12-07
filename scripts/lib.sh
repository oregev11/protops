# Shared helpers for scripts/*.sh; source it right after `set -euo pipefail`.
#
#   step "building image"   -> 12:03:04 [build_model] ==> building image
#   log  "tag: abc1234"     -> 12:03:04 [build_model]     tag: abc1234
#   fail "no Dockerfile"    -> 12:03:04 [build_model] FAILED: no Dockerfile   (exit 1)
#   wait_for URL [secs] / wait_for_run RUN-n [secs]   -> poll until up / until the run finishes
#
# Logs go to stderr, so a script's stdout stays clean for piping. If any command fails,
# the ERR trap reports which step it was in. VERBOSE=1 also traces every command (set -x).

SCRIPT_NAME="$(basename "$0" .sh)"
CURRENT_STEP="start"

# the time of a log line: local, or UTC with a Z when LOG_UTC is set (the cloud scripts: SkyPilot and the API host log in UTC)
ts()   { date ${LOG_UTC:+-u} "+%H:%M:%S${LOG_UTC:+Z}"; }
log()  { printf '%s [%s]     %s\n' "$(ts)" "$SCRIPT_NAME" "$*" >&2; }
step() { CURRENT_STEP="$*"; printf '%s [%s] ==> %s\n' "$(ts)" "$SCRIPT_NAME" "$*" >&2; }
fail() { printf '%s [%s] FAILED: %s\n' "$(ts)" "$SCRIPT_NAME" "$*" >&2; exit 1; }

trap 'printf "%s [%s] FAILED during step: %s (line %s)\n" "$(ts)" "$SCRIPT_NAME" "$CURRENT_STEP" "$LINENO" >&2' ERR

if [ "${VERBOSE:-}" = 1 ]; then set -x; fi

# Wait for a URL to answer 2xx, up to $2 seconds (default 30).
#   wait_for localhost:8101/metadata 30
wait_for() {
  local tries=$(( ${2:-30} * 2 ))
  for _ in $(seq 1 "$tries"); do curl -sf "$1" >/dev/null && return 0; sleep 0.5; done
  fail "no answer from $1 after ${2:-30}s"
}

# Log a run's status every 2s until it finishes, up to $2 seconds (default 300); fail unless
# it succeeded. Needs a `protops` command (the scripts define it as a shell function).
#   wait_for_run RUN-3 600
wait_for_run() {
  local status tries=$(( ${2:-300} / 2 ))
  for _ in $(seq 1 "$tries"); do
    status="$(protops run status "$1" | awk '$1 == "status:" {print $2}')"
    log "$1: $status"
    case "$status" in
      succeeded) return 0 ;;
      failed|cancelled) protops run status "$1" >&2; fail "$1 ended $status" ;;
    esac
    sleep 2
  done
  fail "$1 still $status after ${2:-300}s"
}

# The hub a script talks to is NEVER guessed from the terminal. A script that touches a real hub takes `--env FILE`:
# a file of NAME=value lines, either the `protops_aws.env` that apply.sh wrote or your login file (~/.config/protops/env).
#   take_env_flag "$@"; set -- "${ARGS[@]}"     pulls `--env FILE` out of the arguments into ENV_FILE ('' when absent)
#   load_hub_env                                stops without it; clears any PROTOPS_API_URL/KEY/REGISTRY and AWS_REGION the terminal
#                                               exported, then loads only that file, so a stale export cannot redirect the script
take_env_flag() {
  ARGS=() ENV_FILE=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --env) [ $# -ge 2 ] || fail "--env needs a file, e.g. --env protops_aws.env"; ENV_FILE="$(realpath -m "$2")"; shift 2 ;;   # absolute now: a script may cd later
      --env=*) ENV_FILE="$(realpath -m "${1#--env=}")"; shift ;;
      *) ARGS+=("$1"); shift ;;
    esac
  done
}
require_env_flag() {
  [ -n "$ENV_FILE" ] || fail "which hub? Say it: add --env FILE (protops_aws.env, or your login file ~/.config/protops/env). The terminal's own settings are never used."
}
load_hub_env() {
  require_env_flag
  [ -f "$ENV_FILE" ] || fail "no $ENV_FILE (cloud: scripts/cloud/env.sh aws writes protops_aws.env)"
  unset PROTOPS_API_URL PROTOPS_API_KEY PROTOPS_REGISTRY AWS_REGION
  set -a; source "$ENV_FILE"; set +a
  export PIPENV_DONT_LOAD_ENV=1   # pipenv would otherwise add the repo's .env (a lab box's key) for the names the file lacks
  : "${PROTOPS_API_URL:?$ENV_FILE has no PROTOPS_API_URL}"
  log "hub: $PROTOPS_API_URL (from $ENV_FILE)"   # the target, before anything is done to it
}

# `-h` / `--help` as the first argument: print the script's leading comment block and exit before anything runs.
help_if_asked() { case "${1:-}" in -h|--help) awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; exit 0;; esac; }
