#!/usr/bin/env bash
# Build a shared base image from docker/<name>.Dockerfile.
# Base images hold heavy dependencies only (e.g. PyTorch), never protops code; model images build FROM them.
#
# Usage:     scripts/build_base.sh <name>
# Arguments:
#   <name>   required. The Dockerfile's name under docker/, e.g. hf-base (docker/hf-base.Dockerfile).
# Output:    image protops-<name>:latest
# Logging:   every step is logged to stderr; VERBOSE=1 also traces each command.
# Example:   scripts/build_base.sh hf-base   ->  protops-hf-base:latest   (then: scripts/build_model.sh esm_if)
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"
name="${1:?usage: $0 <name>  (a Dockerfile under docker/, e.g. hf-base)}"
cd "$(dirname "$0")/.."

step "checking docker/$name.Dockerfile"
[ -f "docker/$name.Dockerfile" ] || fail "no docker/$name.Dockerfile (bases: $(ls docker | sed 's/.Dockerfile//' | tr '\n' ' '))"
image="protops-$name"
log "image:   $image:latest"

step "docker build"
started=$SECONDS
docker build -f "docker/$name.Dockerfile" -t "$image:latest" docker/

step "done"
log "built $image:latest in $((SECONDS - started))s"
