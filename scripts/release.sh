#!/usr/bin/env bash
# Cut a release: check the tree and CI, tag vX.Y.Z and push the tag. The tag triggers .github/workflows/release.yml, which
# publishes the platform image ghcr.io/<owner>/protops:X.Y.Z (+ latest) with its OCI labels.
#
# Usage:     scripts/release.sh vX.Y.Z [--notes FILE] [--dry-run] [--skip-ci-check]
# Arguments:
#   vX.Y.Z           required. The version to tag, e.g. v0.1.0.
#   --notes FILE     the release notes: stored in the tag's annotation, which the publish workflow copies into the public
#                    release commit and which a GitHub Release can show. Plain text; no ticket ids or private names.
#   --dry-run        run every check, print what would be tagged and pushed, change nothing.
#   --skip-ci-check  tag even though CI for this commit is not green (e.g. GitHub Actions is unavailable and you ran the
#                    full suite locally: `DATABASE_URL=<test db> pipenv run pytest`). Say so in the release notes.
# Checks:    on `main`, a clean tree, in sync with origin/main, the tag is new, and the `tests` workflow passed on this commit.
# Example:   scripts/release.sh v0.1.0 --dry-run   &&   scripts/release.sh v0.1.0
# Logging:   every step is logged to stderr; VERBOSE=1 also traces each command.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"
cd "$(dirname "$0")/.."

tag="${1:?usage: $0 vX.Y.Z [--notes FILE] [--dry-run] [--skip-ci-check]}"; shift
dry=false; skip_ci=false; notes=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=true; shift ;;
    --skip-ci-check) skip_ci=true; shift ;;
    --notes) notes="${2:?--notes needs a file}"; shift 2 ;;
    *) fail "unknown argument: $1 (see --help)" ;;
  esac
done

step "checking the version"
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "'$tag' is not vX.Y.Z (e.g. v0.1.0)"
git rev-parse -q --verify "refs/tags/$tag" >/dev/null && fail "tag $tag already exists locally"
[ -z "$notes" ] || [ -f "$notes" ] || fail "--notes: no such file: $notes"

step "checking the checkout"
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || fail "not on main: releases are cut from main (git checkout main)"
[ -z "$(git status --porcelain --untracked-files=no)" ] || fail "uncommitted changes: commit or stash them first"
git fetch -q origin main "refs/tags/*:refs/tags/*"
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fail "main is not in sync with origin/main (git pull / git push)"
sha="$(git rev-parse HEAD)"
log "releasing $tag from ${sha:0:12}"

step "checking CI"
if $skip_ci; then
  log "WARNING: --skip-ci-check: CI was NOT verified for ${sha:0:12}"
else
  command -v gh >/dev/null || fail "gh (GitHub CLI) is needed to read CI; or pass --skip-ci-check after a local full-suite run"
  conclusion="$(gh run list --workflow tests --commit "$sha" --json conclusion --jq '[.[].conclusion] | first // "none"')"
  [ "$conclusion" = success ] || fail "CI for ${sha:0:12} is '$conclusion', not 'success'. Wait for it, or if Actions is unavailable run the full suite locally and re-run with --skip-ci-check"
  log "CI is green"
fi

step "tagging and pushing $tag"
if $dry; then
  log "dry run: would run  git tag -a $tag${notes:+ (notes from $notes)}  and  git push origin $tag"
  exit 0
fi
if [ -n "$notes" ]; then git tag -a "$tag" -F <(printf 'protops %s\n\n' "$tag"; cat "$notes"); else git tag -a "$tag" -m "protops $tag"; fi
git push origin "$tag"
log "pushed. Watch the image build: gh run watch  (then: docker pull ghcr.io/<owner>/protops:${tag#v})"
