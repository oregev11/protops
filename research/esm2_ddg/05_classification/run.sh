#!/usr/bin/env bash
# 05 · Can ESM-2 tell stabilizing from neutral from destabilizing?
#
# No protops run and no GPU: this step only analyses what step 03 already paid for.
# It copies step 03's scored table into its own data/ first, so this folder stands alone
# (research skill §2: a step copies what it needs rather than reaching into another step).
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$STEP_DIR/../../.." && pwd)"
SRC="$STEP_DIR/../03_esm2_score/data/scored_mutations.csv"

mkdir -p "$STEP_DIR/data" "$STEP_DIR/plots"

echo "=== 05 · Three-class discrimination ===================================="
echo

echo "--- [1/2] copying step 03's scored mutations into this step -------------"
if [[ ! -s "$SRC" ]]; then
  echo "    missing: $SRC"
  echo "    run step 03 first:  bash $STEP_DIR/../03_esm2_score/run.sh"
  exit 1
fi
cp "$SRC" "$STEP_DIR/data/scored_mutations.csv"
echo "    $(( $(wc -l < "$STEP_DIR/data/scored_mutations.csv") - 1 )) scored mutations"
echo

echo "--- [2/2] per-class ROC-AUC, top-K precision, threshold sensitivity -----"
cd "$REPO_ROOT"
pipenv run python -I "$STEP_DIR/analyze.py" --step-dir "$STEP_DIR"
echo
echo "=== done · read step.md ================================================"
