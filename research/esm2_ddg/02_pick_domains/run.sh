#!/usr/bin/env bash
# 02 · Choose the 40 doubles-richest natural domains and write their sequence files.
#
# No protops run here: this step only reorganises the measurements from step 01's source into the
# files the model needs — one wild-type sequence per domain, and one FASTA of mutants per domain.
#
# It re-reads the original Zenodo CSV rather than step 01's outputs, so this folder stands alone
# (research skill §2: a step reads the previous RUN or the original source, not another step's files).
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$STEP_DIR/../../.." && pwd)"

RAW_DIR="${RAW_DIR:-${TMPDIR:-/tmp}/tsuboyama_raw}"
CSV_NAME="Tsuboyama2023_Dataset2_Dataset3_20230416.csv"
CSV="$RAW_DIR/$CSV_NAME"

echo "=== 02 · Choose domains and build sequence files ======================="
echo "source csv : $CSV"
echo "step dir   : $STEP_DIR"
echo

if [[ ! -s "$CSV" ]]; then
  echo "The source table is missing. Run step 01 first (it downloads and extracts it):"
  echo "    bash $STEP_DIR/../01_data_tsuboyama/run.sh"
  echo "or set RAW_DIR to wherever $CSV_NAME already lives."
  exit 1
fi

echo "--- selecting domains and writing FASTAs --------------------------------"
echo "    (one pass over the table; the length gate is enforced here)"
cd "$REPO_ROOT"
pipenv run python -I "$STEP_DIR/analyze.py" "$CSV" --step-dir "$STEP_DIR"
echo

echo "--- what this step produced ---------------------------------------------"
ls -lh "$STEP_DIR/data/" "$STEP_DIR/plots/"
echo "    per-domain mutant FASTAs: $(ls "$STEP_DIR/data/mutants" | wc -l)"
echo
echo "=== done · next: 03_esm2_score/run.sh (this one spends GPU money) ======="
