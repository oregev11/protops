#!/usr/bin/env bash
# Look inside the hub's S3 bucket (where run results, structures and sequences live), read-only. It finds the bucket by itself.
#
# Usage:     scripts/cloud/s3.sh [ls [PATH] | du [PATH] | get PATH [DIR]] [--bucket NAME] [--region R] [--help]
# Arguments:
#   ls [PATH]     list the folders and files under PATH (default: the top), with sizes (default command)
#   du [PATH]     how many files and bytes are under PATH (what the bucket costs: ≈ $0.023 per GB-month)
#   get PATH [DIR]  download PATH (a file or a folder) into DIR (default ./s3-copy) to open it locally
#   --bucket NAME   skip the lookup (or set STORAGE_S3_BUCKET); `protops whoami` prints it as `storage:`
# Bucket:    --bucket, else STORAGE_S3_BUCKET, else Terraform's `storage_bucket` output (needs infra/aws applied by this checkout).
# Cost/touch: free (a few list requests); changes nothing in the bucket. Uses YOUR aws credentials, not protops': no machine but the API holds the hub's.
# Env:       AWS_REGION (or --region) is required, never guessed. DRY_RUN=1 only prints the aws command.
# Example:   scripts/cloud/s3.sh --region us-east-2 ls          scripts/cloud/s3.sh du          scripts/cloud/s3.sh get runs/RUN-1 ./copy
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

BUCKET="${STORAGE_S3_BUCKET:-}"
take_region_flag "$@"; set -- "${ARGS[@]}"
POSITIONAL=()
while [ $# -gt 0 ]; do
  case "$1" in
    --bucket) BUCKET="${2:?--bucket needs a name}"; shift 2 ;;
    --bucket=*) BUCKET="${1#--bucket=}"; shift ;;
    *) POSITIONAL+=("$1"); shift ;;
  esac
done
set -- "${POSITIONAL[@]+"${POSITIONAL[@]}"}"
COMMAND="${1:-ls}"; [ $# -eq 0 ] || shift
[ "${DRY_RUN:-}" = 1 ] || need aws   # a dry run only prints the command, so it works without the aws CLI
require_region

step "1/2 which bucket?"
if [ -z "$BUCKET" ]; then
  [ "${DRY_RUN:-}" = 1 ] && BUCKET="<storage_bucket from terraform>" || BUCKET="$(tf output -raw storage_bucket 2>/dev/null)" \
    || fail "can't find the bucket: pass --bucket NAME (protops whoami prints it as 'storage:'), or apply the hub from this checkout (scripts/cloud/apply.sh aws)"
fi
log "bucket s3://$BUCKET ($AWS_REGION)"

s3() { if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: aws s3 $*"; else aws s3 "$@" --region "$AWS_REGION"; fi; }
step "2/2 $COMMAND"
case "$COMMAND" in
  ls) s3 ls "s3://$BUCKET/${1:-}" --human-readable ;;
  du) s3 ls "s3://$BUCKET/${1:-}" --recursive --human-readable --summarize | tail -2 ;;
  get) [ $# -ge 1 ] || fail "get needs a PATH: scripts/cloud/s3.sh get runs/RUN-1 [DIR]"
       s3 cp "s3://$BUCKET/$1" "${2:-./s3-copy}/" --recursive ;;
  *) fail "unknown command '$COMMAND' (ls, du or get; see --help)" ;;
esac
