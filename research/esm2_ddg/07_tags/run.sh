#!/usr/bin/env bash
# 07 · How much of ESM-2's error is purification tags?
#
# Step 06 found that the five residues ESM-2 was most wrong about in domain 2MCH all sit
# inside a His-tag -- sequence added for purification, which holds up no structure. This
# step asks the obvious follow-up for all 34 domains: find every purification tag, drop
# every mutation that touches one, and recompute the headline correlations.
#
# No protops run, no GPU, no money: this only re-analyses what step 03 already paid for.
# It copies its inputs into its own data/ first, so this folder stands alone.
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$STEP_DIR/../../.." && pwd)"
SCORED="$STEP_DIR/../03_esm2_score/data/scored_mutations.csv"
FASTA="$STEP_DIR/../02_pick_domains/data/wildtypes.fasta"

mkdir -p "$STEP_DIR/data" "$STEP_DIR/plots"

echo "=== 07 · Purification tags as a source of ESM-2 error =================="
echo

echo "--- [1/2] copying this step's inputs -----------------------------------"
for src in "$SCORED" "$FASTA"; do
  if [[ ! -s "$src" ]]; then
    echo "    missing: $src"
    echo "    run steps 02 and 03 first."
    exit 1
  fi
done
cp "$SCORED" "$STEP_DIR/data/scored_mutations.csv"
cp "$FASTA" "$STEP_DIR/data/wildtypes.fasta"
echo "    $(( $(wc -l < "$STEP_DIR/data/scored_mutations.csv") - 1 )) scored mutations"
echo "    $(grep -c '^>' "$STEP_DIR/data/wildtypes.fasta") wild-type sequences"
echo

echo "--- [2/2] motif sweep, tag calls, correlations with tags dropped -------"
cd "$REPO_ROOT"   # pipenv must run from the repo root, never from a step directory
pipenv run python -I "$STEP_DIR/analyze.py" --step-dir "$STEP_DIR"
echo
echo "=== done · read step.md ================================================"
