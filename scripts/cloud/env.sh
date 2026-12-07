#!/usr/bin/env bash
# Write how to reach the cloud hub to a git-ignored protops_aws.env, for your laptop.
#
#   scripts/cloud/env.sh aws                     # -> ./protops_aws.env  (PROTOPS_API_URL, PROTOPS_API_KEY, PROTOPS_REGISTRY, AWS_REGION)
#   protops login --from protops_aws.env        # once; then every protops command talks to the hub through its API
#
# A laptop holds no DB or storage credentials any more: only the API's address and the users' key. Nothing here reaches the DB.
# The file holds the API key (mode 600, git-ignored): treat it like a password.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

[ "${1:-aws}" = aws ] || fail "only 'aws' is supported (got '$1')"
need terraform
OUT="$ENV_FILE"

step "reading the hub's outputs (terraform state in S3)"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: would write $OUT from: api_url, api_key, registry, region"; exit 0; fi
API_URL="$(tf output -raw api_url)"
API_KEY="$(tf output -raw api_key)"
REGISTRY="$(tf output -raw registry)"
REGION="$(tf output -json storage_env | python3 -c 'import json,sys; print(json.load(sys.stdin)["STORAGE_S3_REGION"])')"

step "writing $OUT"
umask 077
{
  echo "# protops cloud hub ($(date -u +%FT%TZ)); written by scripts/cloud/env.sh. Contains the API key: do not commit."
  echo "PROTOPS_API_URL=$API_URL"
  echo "PROTOPS_API_KEY=$API_KEY"
  echo "PROTOPS_REGISTRY=$REGISTRY"
  echo "AWS_REGION=$REGION"
} > "$OUT"
sed -E 's#^(PROTOPS_API_KEY=).+#\1****#' "$OUT" >&2   # show it with the key hidden
log "wrote $OUT. Use it, once per machine: protops login --from $OUT"
