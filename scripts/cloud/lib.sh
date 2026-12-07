# Shared helpers for scripts/cloud/*.sh (the cloud hub: infra/aws). Source after `set -euo pipefail`.
# Verbose by default: every step says what it does and what it may cost; DRY_RUN=1 only prints the terraform commands.
#
#   tf plan        -> terraform -chdir=infra/aws plan   (backend from infra/aws/backend.hcl, written by bootstrap.sh)
#   need aws terraform
#   confirm "apply to account 1234 (us-east-2)?"      -> asks unless YES=1

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export LOG_UTC=1   # SkyPilot, the API host and `date -u` speak UTC: so do these scripts, or logs cannot be lined up
source "$REPO/scripts/lib.sh"

INFRA="${INFRA:-$REPO/infra/aws}"
# The hub's connection file, one per cloud service: protops_aws.env (written by env.sh, read by login and the other scripts).
ENV_FILE="${ENV_FILE:-$REPO/protops_aws.env}"

# THE REGION IS NEVER GUESSED: a wrong default once built half a hub in another region. You say it, either way:
#   export AWS_REGION=us-east-2                      once per terminal (the protops_aws.env that apply.sh writes sets it too)
#   scripts/cloud/apply.sh aws --region us-east-2    or as a parameter of the one script
# ~/.aws/config and AWS_DEFAULT_REGION are not read.
# `take_region_flag "$@"; set -- "${ARGS[@]}"` pulls `--region R` out of a script's arguments into AWS_REGION; `require_region` stops without one.
take_region_flag() {
  ARGS=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --region) [ $# -ge 2 ] || fail "--region needs a value, e.g. --region us-east-2"; AWS_REGION="$2"; shift 2 ;;
      --region=*) AWS_REGION="${1#--region=}"; shift ;;
      *) ARGS+=("$1"); shift ;;
    esac
  done
}
require_region() {
  [ -n "${AWS_REGION:-}" ] || fail "which AWS region? Say it: export AWS_REGION=us-east-2 (this terminal), or add --region us-east-2 to this command. Nothing is guessed."
  [[ "$AWS_REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || fail "'$AWS_REGION' does not look like an AWS region (e.g. us-east-2, eu-west-1)"
  export AWS_REGION
}
# The region this hub's Terraform state was created in (bootstrap.sh wrote it to infra/aws/backend.hcl): '' before the first apply.
backend_region() { sed -n 's/^region *= *"\(.*\)".*/\1/p' "$INFRA/backend.hcl" 2>/dev/null || true; }

# Fail early, with the install hint, when a tool is missing.
need() {
  for tool in "$@"; do
    command -v "$tool" >/dev/null || fail "'$tool' is not installed (aws: https://aws.amazon.com/cli/ · terraform >= 1.10: https://developer.hashicorp.com/terraform/install)"
  done
}

# terraform in infra/aws. First use runs `init` with the backend the bootstrap wrote.
tf() {
  if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: terraform -chdir=infra/aws $*"; return 0; fi
  [ -f "$INFRA/backend.hcl" ] || fail "no infra/aws/backend.hcl: run scripts/cloud/bootstrap.sh $CLOUD once first"
  [ -d "$INFRA/.terraform" ] || terraform -chdir="$INFRA" init -input=false -backend-config=backend.hcl >&2
  terraform -chdir="$INFRA" "$@"
}

confirm() {
  [ "${YES:-}" = 1 ] && return 0
  read -r -p "$1 [y/N] " answer
  [ "$answer" = y ] || fail "not confirmed"
}

# The account and region terraform will act on, so nobody applies to the wrong one.
whoami_aws() {
  aws sts get-caller-identity --query '[Account,Arn]' --output text >&2 || fail "no working AWS credentials (aws configure / AWS_PROFILE)"
}

# This machine's public IP as a /32 (what the DB and the VMs' ssh admit).
my_cidr() {
  local ip
  ip="$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')"
  [ -n "$ip" ] || fail "couldn't find this machine's public IP (give the CIDRs as arguments)"
  echo "$ip/32"
}

# infra/aws/allowed_cidrs.auto.tfvars.json from the arguments (git-ignored; terraform reads it by itself).
# One ECR repository per model of this checkout (models/<name>/Dockerfile -> protops-model-<name with _ -> ->), plus the runner's:
# writes infra/aws/ecr_repositories.auto.tfvars.json (git-ignored; wins over `ecr_repositories` in terraform.tfvars). Prints the list to stderr.
write_ecr_repositories() {
  local names=(protops) dockerfile model
  for dockerfile in "$REPO"/models/*/Dockerfile; do model="$(basename "$(dirname "$dockerfile")")"; names+=("protops-model-${model//_/-}"); done
  printf '{"ecr_repositories": [%s]}\n' "$(printf '"%s",' "${names[@]}" | sed 's/,$//')" > "$INFRA/ecr_repositories.auto.tfvars.json"
  cat "$INFRA/ecr_repositories.auto.tfvars.json" >&2
}

write_allowed_cidrs() {
  printf '{"allowed_cidrs": [%s]}\n' "$(printf '"%s",' "$@" | sed 's/,$//')" > "$INFRA/allowed_cidrs.auto.tfvars.json"
  cat "$INFRA/allowed_cidrs.auto.tfvars.json" >&2
}

# Build the runner image from this checkout, push it (tagged with the commit; refuses uncommitted changes) and point ECR's `latest` at it:
# the API host pulls :latest. Needs protops_aws.env sourced and a docker login to $PROTOPS_REGISTRY.
push_runner_image() {
  # `protops images push` ships whatever `protops:latest` is right now, and anyone's `docker compose build` rewrites that tag:
  # build it here, from this checkout, so what the cloud runs is exactly the commit it is tagged with (cached layers: fast)
  log "building protops:latest from commit $(git -C "$REPO" rev-parse --short HEAD)"
  docker build -q -t protops:latest --build-arg GIT_SHA="$(git -C "$REPO" rev-parse HEAD)" "$REPO" >/dev/null
  aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$PROTOPS_REGISTRY"
  (cd "$REPO" && PYTHONPATH=src pipenv run python -m protops_cli images push runner)   # refuses a checkout with uncommitted changes
  # the push tags the image with its commit; the API host's boot script pulls :latest, so point `latest` at the same image
  COMMIT_TAG="$(git -C "$REPO" rev-parse HEAD | cut -c1-12)"
  MANIFEST="$(aws ecr batch-get-image --region "$AWS_REGION" --repository-name protops --image-ids "imageTag=$COMMIT_TAG" --query 'images[0].imageManifest' --output text)"
  aws ecr put-image --region "$AWS_REGION" --repository-name protops --image-tag latest --image-manifest "$MANIFEST" > /dev/null || log "ECR already has :latest on this image"
}

# `-h` / `--help` as the first argument: print the script's leading comment block and exit before anything runs.
help_if_asked() { case "${1:-}" in -h|--help) awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; exit 0;; esac; }
