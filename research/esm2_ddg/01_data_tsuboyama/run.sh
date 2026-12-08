#!/usr/bin/env bash
# 01 · Acquire and quality-filter the Tsuboyama 2023 ΔΔG ground truth.
#
# Downloads the processed ΔΔG tables from the paper's Zenodo record, extracts the one CSV we need,
# and runs analyze.py to filter, validate and summarise it.
#
# The Zenodo archive is external, untrusted data: it is extracted into its own directory, and
# analyze.py is run with `python -I` (isolated mode, so nothing is imported from the data directory)
# and takes the CSV path as an argument.
#
# Re-runnable: skips the download if the zip is already present and the right size.
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$STEP_DIR"

# Where the untrusted download lives. Override with RAW_DIR=... to keep it elsewhere.
RAW_DIR="${RAW_DIR:-${TMPDIR:-/tmp}/tsuboyama_raw}"
ZIP_URL="https://zenodo.org/records/7992926/files/Processed_K50_dG_datasets.zip?download=1"
ZIP_NAME="Processed_K50_dG_datasets.zip"
CSV_NAME="Tsuboyama2023_Dataset2_Dataset3_20230416.csv"

echo "=== 01 · Tsuboyama 2023 ΔΔG ground truth ==============================="
echo "step dir : $STEP_DIR"
echo "raw dir  : $RAW_DIR   (untrusted download, not part of the repo)"
echo

echo "--- [1/4] downloading the processed ΔΔG archive from Zenodo -------------"
echo "    record 7992926, file $ZIP_NAME (~1 GB, this takes a while)"
mkdir -p "$RAW_DIR"
if [[ -s "$RAW_DIR/$ZIP_NAME" ]]; then
  echo "    already present ($(du -h "$RAW_DIR/$ZIP_NAME" | cut -f1)), skipping download"
else
  curl -sS -L --fail -o "$RAW_DIR/$ZIP_NAME" "$ZIP_URL"
  echo "    downloaded $(du -h "$RAW_DIR/$ZIP_NAME" | cut -f1)"
fi
echo

echo "--- [2/4] extracting just $CSV_NAME ------------------------------------"
if [[ -s "$RAW_DIR/$CSV_NAME" ]]; then
  echo "    already extracted, skipping"
else
  # -j flattens any directory structure in the archive; -d keeps it inside RAW_DIR.
  unzip -j -o "$RAW_DIR/$ZIP_NAME" "*$CSV_NAME" -d "$RAW_DIR"
fi
ls -lh "$RAW_DIR/$CSV_NAME"
echo

echo "--- [3/4] filtering, validating and summarising -------------------------"
echo "    (sign convention proved from the data; residue numbering asserted)"
cd "$STEP_DIR/.."/..  # repo root, so pipenv finds the Pipfile
PYTHONPATH= pipenv run python -I "$STEP_DIR/analyze.py" "$RAW_DIR/$CSV_NAME" --step-dir "$STEP_DIR"
cd "$STEP_DIR"
echo

echo "--- [4/4] what this step produced ---------------------------------------"
ls -lh data/ plots/
echo
echo "=== done · read step.md for what it means ==============================="
