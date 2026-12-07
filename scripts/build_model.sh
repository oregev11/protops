#!/usr/bin/env bash
# Build one model image from models/<name>/.
#
# Usage:     scripts/build_model.sh <model>
# Arguments:
#   <model>  required. The model's folder name under models/, e.g. mock_model
#            (must contain a Dockerfile).
# Environment: DOCKER_BUILD_ARGS  optional extra `docker build` args, e.g. "--build-arg ACCEPT_ROSETTA_LICENSE=yes".
# Output:    image protops-model-<model, with _ -> ->, tagged :<git short sha> and :latest
# Logging:   every step is logged to stderr; VERBOSE=1 also traces each command.
# Example:   scripts/build_model.sh mock_model   ->  protops-model-mock-model:abc1234 (+ :latest)
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"
name="${1:?usage: $0 <model>  (a folder name under models/, e.g. mock_model)}"
cd "$(dirname "$0")/.."

step "checking models/$name/Dockerfile"
[ -f "models/$name/Dockerfile" ] || fail "no models/$name/Dockerfile (models: $(ls models | grep -v README | tr '\n' ' '))"
image="protops-model-${name//_/-}"
sha="$(git rev-parse --short HEAD)"
log "image:   $image"
log "tags:    $sha (git HEAD), latest"
log "context: $(pwd) (repo root, so the Dockerfile can copy the harness from src/)"

# a model that builds FROM a shared base (FROM protops-hf-base) needs that base on this machine; Docker would otherwise
# look for it on Docker Hub and fail with "pull access denied". Build it first (after `docker rmi` or on a new machine).
base="$(sed -n 's/^FROM \(protops-[^ :]*\).*/\1/p' "models/$name/Dockerfile" | head -1)"
if [ -n "$base" ] && ! docker image inspect "$base:latest" >/dev/null 2>&1; then
  step "the base image $base is not on this machine: building it first"
  scripts/build_base.sh "${base#protops-}"
fi

step "docker build"
started=$SECONDS
# the commit goes into the image as an OCI label: a run records it, `protops run reproduce` rebuilds from it
full_sha="$(git rev-parse HEAD)"
dirty=false; [ -z "$(git status --porcelain --untracked-files=no)" ] || { dirty=true; log "WARNING: uncommitted changes: the image is labelled dirty and cannot be rebuilt from its commit"; }
# and the model contract version it implements: a runner refuses an image whose contract it does not support
contract="$(sed -n 's/^CONTRACT_VERSION *= *\([0-9][0-9]*\).*/\1/p' src/protops_model_harness/contract.py)"
[ -n "$contract" ] || fail "cannot read CONTRACT_VERSION from src/protops_model_harness/contract.py"
# the repo it was built from, without credentials: a fork's runs stay reproducible when its commit is no longer on a branch
source="$(git remote get-url origin 2>/dev/null | sed -E 's#(https?://)[^/@]*@#\1#; s#^git@([^:]*):#https://\1/#; s#\.git$##' || true)"
# DOCKER_BUILD_ARGS="--build-arg K=V ..." passes extra build args (e.g. a model that needs a license accepted)
# shellcheck disable=SC2086
docker build -f "models/$name/Dockerfile" -t "$image:$sha" -t "$image:latest" ${DOCKER_BUILD_ARGS:-} \
  --label "org.opencontainers.image.revision=$full_sha" --label "protops.build.dirty=$dirty" --label "protops.contract=$contract" ${source:+--label "org.opencontainers.image.source=$source"} .

step "done"
log "built $image:$sha and $image:latest in $((SECONDS - started))s"
log "next:  scripts/smoke_model.sh $name"
