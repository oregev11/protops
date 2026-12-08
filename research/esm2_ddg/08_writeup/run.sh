#!/usr/bin/env bash
# 08 · The two deliverables of the brief: the report and the one-slide abstract.
#
# The brief (../BRIEF.md) asks for a short academic report and a single-slide visual
# summary. REPORT.md is written prose and lives in this folder as it is. The slide is
# *generated* from the numbers the earlier steps wrote, never hand-drawn, so it cannot
# drift away from them: re-run a step and re-run this, and the slide follows.
#
# No protops run, no GPU, no money -- this only re-reads what steps 03-07 already paid for.
# It copies its inputs into its own data/ first, so this folder stands alone.
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESEARCH_DIR="$(cd "$STEP_DIR/.." && pwd)"
REPO_ROOT="$(cd "$RESEARCH_DIR/../.." && pwd)"

mkdir -p "$STEP_DIR/data" "$STEP_DIR/plots"

echo "=== 08 · write-up: report + one-slide abstract =========================="
echo

echo "--- [1/3] copying this step's inputs -----------------------------------"
# Each input is the JSON summary a step wrote next to its own plots, plus step 04's
# scored table (the slide's decile curve is a re-grouping of it). The JSONs are committed;
# the 8.4 MB scored table is git-ignored here -- five identical copies are already tracked in
# steps 03-07 -- so this copy is what restores it.
copy_input() {
  local src="$1" dst="$2"
  if [[ ! -s "$src" ]]; then
    echo "    missing: $src"
    echo "    run the earlier steps first (see ../PROGRESS.md 'How to re-run it')."
    exit 1
  fi
  cp "$src" "$STEP_DIR/data/$dst"
  echo "    $dst  <-  ${src#"$RESEARCH_DIR"/}"
}
copy_input "$RESEARCH_DIR/04_correlation/data/correlation_summary.json"    correlation_summary.json
copy_input "$RESEARCH_DIR/04_correlation/data/scored_mutations.csv"        scored_mutations.csv
copy_input "$RESEARCH_DIR/05_classification/data/classification_summary.json" classification_summary.json
copy_input "$RESEARCH_DIR/06_structure/data/position_summary.json"        position_summary.json
copy_input "$RESEARCH_DIR/07_tags/data/tag_summary.json"                  tag_summary.json
echo

echo "--- [2/3] writing plots/abstract_slide.html ----------------------------"
# The HTML *is* the slide: one self-contained page, every number read from the JSONs above.
# Open it in a browser to present it; Print -> Save as PDF when a file has to be sent.
cd "$REPO_ROOT"   # pipenv must run from the repo root, never from a step directory
pipenv run python -I "$STEP_DIR/make_slide_html.py" --step-dir "$STEP_DIR"
echo

echo "--- [3/3] rendering plots/abstract_slide.png ---------------------------"
# Markdown cannot embed a web page, so step.md / README.md / PROGRESS.md show a PNG. It is a
# screenshot of the HTML above, never a second drawing -- there is one design, not two that
# can drift apart. This needs a browser; without one the committed PNG simply stays as it is.
render_png() {
  local html="file://$STEP_DIR/plots/abstract_slide.html" out="$STEP_DIR/plots/abstract_slide.png"
  # The profile must live in a NON-hidden directory: the snap confinement that ships firefox and
  # chromium on Ubuntu denies dotfiles in $HOME, and gives each snap its own private /tmp.
  local scratch="$HOME/slide-render"
  mkdir -p "$scratch"
  local chrome
  if chrome="$(command -v chromium || command -v chromium-browser || command -v google-chrome)"; then
    echo "    rendering with $chrome"
    # --user-data-dir is what keeps this out of the user's own browser profile: without it
    # chromium attaches to the running session and either refuses or writes into a live profile.
    "$chrome" --headless --disable-gpu --no-first-run --no-default-browser-check \
              --user-data-dir="$scratch/chromium" --window-size=1920,1080 \
              --screenshot="$out" "$html" && [[ -s "$out" ]] && return 0
    echo "    chromium did not produce a file; trying firefox"
  fi
  if command -v firefox >/dev/null 2>&1; then
    echo "    rendering with firefox (its own profile, so your open browser is untouched)"
    mkdir -p "$scratch/profile"
    MOZ_NO_REMOTE=1 firefox --headless --new-instance --profile "$scratch/profile" \
        --window-size=1920,1080 --screenshot "$out" "$html" && [[ -s "$out" ]] && return 0
  fi
  return 1
}
if render_png; then
  echo "    wrote $STEP_DIR/plots/abstract_slide.png"
else
  echo
  echo "    !! NO BROWSER COULD RENDER THE SLIDE."
  echo "    !! plots/abstract_slide.html is current; plots/abstract_slide.png is NOT."
  echo "    !! The markdown (README.md, step.md) embeds the PNG, so it would show stale numbers."
  echo "    !! Open the HTML instead, or re-run this step where chromium or firefox exists."
  exit 1
fi

# The PNG is a screenshot, so it is only as current as the page it was taken from. Say so loudly
# rather than let the docs' "it cannot drift" claim quietly stop being true.
if [[ "$STEP_DIR/plots/abstract_slide.html" -nt "$STEP_DIR/plots/abstract_slide.png" ]]; then
  echo "    !! STALE: abstract_slide.html is newer than abstract_slide.png"
  exit 1
fi
echo
echo "=== done · read REPORT.md, then plots/abstract_slide.html ============="
