"""05 · Can ESM-2 tell stabilizing from neutral from destabilizing, for single point mutations?

Run via ``run.sh``. Pure analysis, no model and no GPU. **Single point mutations only**; rows with
more than one substitution are dropped here and counted.

Step 04 asked whether the ESM-2 score *ranks* mutations the way the measurement does. This step asks
the question the research was commissioned with: can it put a mutation in the right **class** --
stabilizing, neutral or destabilizing.

Four deliberate choices about how that is measured:

1. **ROC-AUC, not accuracy.** The classes are imbalanced (singles are ~55% destabilizing and only
   ~4% stabilizing). A classifier that answers "destabilizing" every time would score 55% accuracy
   while being useless. ROC-AUC asks a question immune to that: given one mutation from the class
   and one from outside it, how often does the score rank them correctly? 0.5 is a coin flip
   whatever the class sizes are.

2. **One-vs-rest per class.** "Three-class discrimination" is really three questions, and ESM-2 is
   expected to be good at one of them (spotting destabilizing mutations) and poor at another
   (spotting stabilizing ones), so one pooled number would hide the finding.

3. **Top-K precision as well, with its uncertainty.** AUC is a ranking statistic over the whole
   set; a protein engineer does something narrower -- rank the candidates, take the best handful,
   make them. "Of the K mutations ESM-2 likes most, how many are truly stabilizing?" is the number
   that decides whether the score is usable, reported against the base rate because beating the
   base rate is the only thing that counts as useful. **Each precision is reported as a count and
   with a 95% interval**, because at K = 10 a precision of 30% is three mutations and its interval
   is about ±28 percentage points: without that, a small-K figure invites a confidence nobody
   should have.

4. **Two neutral bands.** The brief asks for a ±0.5 kcal/mol band; ±1.0 is reported beside it as a
   sensitivity check, so a reader can see which conclusions depend on where the line was drawn.

--------------------------------------------------------------------------------------------------
Inputs, outputs, sections
--------------------------------------------------------------------------------------------------
Reads  ``data/scored_mutations.csv`` -- one scored mutation per row (from step 03, RUN-50 … RUN-85).
Writes ``data/classification_summary.json``, and in ``plots/``: ``auc_by_class.png``,
       ``roc_curves.png``, ``score_by_class.png``, ``top_k_precision.png``, ``summary.png``.

Sections: 1. load the scored singles · 2. per-class AUC at each band · 3. top-K precision with
intervals · 4. write the table · 5. the figures.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT))

from ddg_stats import bootstrap_ci, roc_auc  # noqa: E402
from tsuboyama import classify  # noqa: E402

CLASSES = ["destabilizing", "neutral", "stabilizing"]
CLASS_COLORS = {"destabilizing": "#C44E52", "neutral": "#937860", "stabilizing": "#4C72B0"}
SINGLE_COLOR = "#4C72B0"
TOP_K = [10, 50, 100, 500, 1000]
N_BOOT = 600
BANDS = (0.5, 1.0)


def load_scored_singles(path: Path) -> tuple[list[dict], int]:
    """Every scored single mutation, plus the number of multi-substitution rows dropped."""
    rows, dropped = [], 0
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            if int(row["n_sub"]) != 1:
                dropped += 1
                continue
            rows.append({"domain": row["domain"], "ddg": float(row["ddg_kcal_mol"]),
                         "mm": float(row["esm2_mm"])})
    return rows, dropped


def class_scores(mm: np.ndarray, labels: np.ndarray, target: str) -> np.ndarray:
    """The one-vs-rest score for `target`, oriented so that higher means "more likely this class".

    ESM-2's score reads "higher = more natural". A stabilizing mutation should therefore score
    high, a destabilizing one low -- so destabilizing is detected by the *negated* score. Neutral
    is not a direction at all but a band in the middle, and no monotone score can separate a middle
    band from both tails; it is scored by closeness to the score typical of neutral mutations.
    """
    if target == "stabilizing":
        return mm
    if target == "destabilizing":
        return -mm
    centre = np.median(mm[labels == "neutral"])
    return -np.abs(mm - centre)


def auc_by_class(rows: list[dict], band: float) -> dict:
    """One-vs-rest ROC-AUC for each of the three classes at this neutral band."""
    mm = np.array([r["mm"] for r in rows])
    labels = np.array([classify(r["ddg"], band) for r in rows])
    per_class = {}
    print(f"\n  classes at ±{band} kcal/mol (n={len(rows):,})")
    print(f"    {'class':15s} {'n':>7s} {'base rate':>10s} {'ROC-AUC':>20s}")
    for name in CLASSES:
        positive = labels == name
        n_pos = int(positive.sum())
        if n_pos < 10 or n_pos == len(rows):
            print(f"    {name:15s} {n_pos:7d}  (too few to score)")
            per_class[name] = {"n": n_pos, "auc": None}
            continue

        # CALCULATION: one-vs-rest ROC-AUC for this class
        #   AUC = P(score of a random member of the class > score of a random non-member)
        # On: all scored singles, labelled by the ±band rule of step 01.
        # Why AUC and not accuracy or F1: the classes are imbalanced (stabilizing is ~4% of
        # singles), so accuracy is dominated by the majority class and cannot distinguish a useful
        # score from a constant answer. AUC is invariant to the class sizes.
        # How to read it: 0.5 is a coin flip, 1.0 is perfect separation. Because the score is
        # oriented per class (see `class_scores`), a value *below* 0.5 would mean the score points
        # the wrong way for that class.
        score = class_scores(mm, labels, name)
        auc = roc_auc(score, positive)
        lo, hi = bootstrap_ci(roc_auc, score, positive, n_boot=N_BOOT, seed=3)
        per_class[name] = {"n": n_pos, "base_rate": round(n_pos / len(rows), 4),
                           "auc": round(auc, 4), "auc_lo": round(lo, 4), "auc_hi": round(hi, 4)}
        print(f"    {name:15s} {n_pos:7d} {100 * n_pos / len(rows):9.1f}% "
              f"{auc:8.3f} [{lo:.3f},{hi:.3f}]")
    return per_class


def top_k_precision(rows: list[dict], band: float) -> dict:
    """Of the K mutations ESM-2 likes most, how many are truly stabilizing (or destabilizing)?

    Reported as a count, a precision, a 95% interval and an enrichment over the base rate. The
    count and the interval are not decoration: at K = 10 a precision of 30% is three mutations.
    """
    mm = np.array([r["mm"] for r in rows])
    labels = np.array([classify(r["ddg"], band) for r in rows])
    order = np.argsort(-mm)          # ESM-2's favourites first
    result = {}
    for name in ("stabilizing", "destabilizing"):
        positive = labels == name
        base = float(positive.mean())
        at_k = {}
        for k in TOP_K:
            if k > len(rows):
                continue
            hits = int(positive[order[:k]].sum())
            precision = hits / k

            # CALCULATION: 95% interval on a top-K precision
            #   se = sqrt(p(1-p)/k);  interval = p ± 1.96·se   (normal approximation)
            # On: the K mutations with the highest esm2_mm.
            # Why it is reported at all: K is small at the head of the ranking, so the precision
            # there is a handful of events. Without an interval, "30% at top-10" reads like a
            # measured rate when it is 3 successes out of 10 and consistent with a wide range.
            # How to read it: compare the LOWER end of the interval with the base rate -- if the
            # lower end is above it, the enrichment survives the uncertainty.
            standard_error = float(np.sqrt(max(precision * (1 - precision), 1e-12) / k))
            at_k[k] = {
                "hits": hits,
                "precision": round(precision, 4),
                "ci_lo": round(max(0.0, precision - 1.96 * standard_error), 4),
                "ci_hi": round(min(1.0, precision + 1.96 * standard_error), 4),
                "enrichment": round(precision / base, 2) if base > 0 else None,
            }
        result[name] = {"base_rate": round(base, 4), "at_k": at_k}

    stabilizing = result["stabilizing"]
    print(f"    top-K precision for STABILIZING "
          f"(base rate {100 * stabilizing['base_rate']:.2f}%):")
    for k, entry in stabilizing["at_k"].items():
        print(f"      top {k:5d}: {entry['hits']:4d}/{k:<5d} = {100 * entry['precision']:5.1f}% "
              f"[{100 * entry['ci_lo']:4.1f}, {100 * entry['ci_hi']:5.1f}]  "
              f"{entry['enrichment']:.1f}x base")
    return result


def write_table(data: Path, results: dict, n_dropped: int) -> None:
    (data / "classification_summary.json").write_text(json.dumps({
        "scope": "single point mutations only",
        "multi_substitution_rows_dropped": n_dropped,
        "bands": results,
    }, indent=2))
    print("\nwrote data/classification_summary.json")


# ------------------------------------------------------------------------------------------------
# figures
# ------------------------------------------------------------------------------------------------
def _roc_curve(score: np.ndarray, positive: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(-score)
    hits = np.cumsum(positive[order])
    misses = np.cumsum(~positive[order])
    return misses / max(misses[-1], 1), hits / max(hits[-1], 1)


def plot_auc(results: dict, plots: Path) -> None:
    """AUC per class at both bands, with the coin-flip line — weak everywhere, best on destabilizing."""
    figure, axes = plt.subplots(figsize=(8.6, 4.8))
    width = 0.36
    positions = np.arange(len(CLASSES))
    for offset, band in zip((-width / 2, width / 2), BANDS):
        per_class = results[str(band)]["per_class"]
        values = [per_class[c]["auc"] or 0 for c in CLASSES]
        errors = [[(per_class[c]["auc"] or 0) - (per_class[c].get("auc_lo") or 0) for c in CLASSES],
                  [(per_class[c].get("auc_hi") or 0) - (per_class[c]["auc"] or 0) for c in CLASSES]]
        bars = axes.bar(positions + offset, values, width, yerr=errors, capsize=4,
                        color=[CLASS_COLORS[c] for c in CLASSES],
                        alpha=1.0 if band == 0.5 else 0.55,
                        label=f"neutral band ±{band}")
        for bar, value in zip(bars, values):
            axes.text(bar.get_x() + bar.get_width() / 2, value + 0.012, f"{value:.3f}",
                      ha="center", fontsize=8)
    axes.axhline(0.5, color="k", ls="--", lw=1.1)
    axes.text(2.35, 0.512, "coin flip", fontsize=8, color="0.3")
    axes.set_xticks(positions, CLASSES)
    axes.set_ylim(0.45, 0.80)
    axes.set_ylabel("ROC-AUC (one class vs the rest)")
    axes.set_title("As a three-class classifier the score is weak everywhere\n"
                   "best on destabilizing, worst where a designer looks "
                   "(RUN-50 … RUN-85, single mutations)")
    axes.legend(frameon=False, loc="upper right", fontsize=9)
    figure.tight_layout()
    figure.savefig(plots / "auc_by_class.png", dpi=150)
    plt.close(figure)
    print("  plots/auc_by_class.png")


def plot_roc_curves(rows: list[dict], plots: Path) -> None:
    """The ROC curves behind the AUCs, at the ±0.5 band."""
    mm = np.array([r["mm"] for r in rows])
    labels = np.array([classify(r["ddg"], 0.5) for r in rows])
    figure, axes = plt.subplots(figsize=(5.8, 5.6))
    for name in CLASSES:
        positive = labels == name
        if positive.sum() < 10:
            continue
        x, y = _roc_curve(class_scores(mm, labels, name), positive)
        axes.plot(x, y, color=CLASS_COLORS[name], lw=2,
                  label=f"{name} (n={int(positive.sum()):,})")
    axes.plot([0, 1], [0, 1], color="k", ls="--", lw=1)
    axes.set_xlabel("false positive rate")
    axes.set_ylabel("true positive rate")
    axes.set_title("ROC per class, single mutations\n(±0.5 kcal/mol band, RUN-50 … RUN-85)")
    axes.legend(frameon=False, loc="lower right", fontsize=8)
    figure.tight_layout()
    figure.savefig(plots / "roc_curves.png", dpi=150)
    plt.close(figure)
    print("  plots/roc_curves.png")


def plot_score_by_class(rows: list[dict], plots: Path) -> None:
    """The score distribution of each class: overlapping, which is why the AUCs are what they are."""
    mm = np.array([r["mm"] for r in rows])
    labels = np.array([classify(r["ddg"], 0.5) for r in rows])
    figure, axes = plt.subplots(figsize=(8.4, 4.8))
    bins = np.linspace(-14, 4, 80)
    for name in CLASSES:
        values = mm[labels == name]
        axes.hist(values, bins=bins, density=True, histtype="step", lw=2,
                  color=CLASS_COLORS[name], label=f"{name} (n={len(values):,})")
        axes.axvline(np.median(values), color=CLASS_COLORS[name], ls=":", lw=1.2)
    axes.set_xlabel("ESM-2 masked-marginal score (esm2_mm)")
    axes.set_ylabel("density")
    axes.set_title("The classes separate a little, and overlap a lot\n"
                   "dotted lines are class medians (single mutations, ±0.5 band)")
    axes.legend(frameon=False, fontsize=9)
    figure.tight_layout()
    figure.savefig(plots / "score_by_class.png", dpi=150)
    plt.close(figure)
    print("  plots/score_by_class.png")


def plot_topk(results: dict, plots: Path) -> None:
    """Top-K precision against the base rate, with intervals — the operational number."""
    stabilizing = results["0.5"]["top_k"]["stabilizing"]
    ks = list(stabilizing["at_k"].keys())
    precision = np.array([stabilizing["at_k"][k]["precision"] for k in ks])
    lows = np.array([stabilizing["at_k"][k]["ci_lo"] for k in ks])
    highs = np.array([stabilizing["at_k"][k]["ci_hi"] for k in ks])
    base = stabilizing["base_rate"]

    figure, axes = plt.subplots(figsize=(8.4, 5.0))
    positions = np.arange(len(ks))
    axes.bar(positions, 100 * precision, color=SINGLE_COLOR,
             yerr=[100 * (precision - lows), 100 * (highs - precision)], capsize=5)
    axes.axhline(100 * base, color=CLASS_COLORS["destabilizing"], ls="--", lw=1.5,
                 label=f"base rate {100 * base:.2f}%")
    for position, k in zip(positions, ks):
        entry = stabilizing["at_k"][k]
        axes.text(position, 100 * entry["ci_hi"] + 1.2,
                  f"{entry['hits']}/{k}\n{entry['enrichment']:.1f}×",
                  ha="center", fontsize=8.5)
    axes.set_xticks(positions, [f"top {k}" for k in ks])
    axes.set_ylabel("% of them truly stabilizing")
    axes.set_title("The operational number: a shortlist from the head of the ranking\n"
                   "one in three of the top 50 is genuinely stabilizing — but note the counts\n"
                   "(bars = 95% intervals; single mutations, ±0.5 band)")
    axes.legend(frameon=False, fontsize=9)
    figure.tight_layout()
    figure.savefig(plots / "top_k_precision.png", dpi=150)
    plt.close(figure)
    print("  plots/top_k_precision.png")


def plot_summary(results: dict, plots: Path) -> None:
    """The step at a glance: the three AUCs, and the top-K enrichment that actually matters."""
    figure = plt.figure(figsize=(11.5, 4.5))
    grid = figure.add_gridspec(1, 2, width_ratios=[1, 1.25])

    axes = figure.add_subplot(grid[0, 0])
    per_class = results["0.5"]["per_class"]
    values = [per_class[c]["auc"] or 0 for c in CLASSES]
    bars = axes.bar(CLASSES, values, color=[CLASS_COLORS[c] for c in CLASSES])
    for bar, value in zip(bars, values):
        axes.text(bar.get_x() + bar.get_width() / 2, value + 0.008, f"{value:.3f}",
                  ha="center", fontsize=9, weight="bold")
    axes.axhline(0.5, color="k", ls="--", lw=1.1)
    axes.set_ylim(0.45, 0.78)
    axes.set_ylabel("ROC-AUC")
    axes.set_title("Weak as a classifier", fontsize=10)
    axes.tick_params(axis="x", labelsize=8)

    axes = figure.add_subplot(grid[0, 1])
    stabilizing = results["0.5"]["top_k"]["stabilizing"]
    ks = list(stabilizing["at_k"].keys())
    precision = [100 * stabilizing["at_k"][k]["precision"] for k in ks]
    lows = [100 * stabilizing["at_k"][k]["ci_lo"] for k in ks]
    highs = [100 * stabilizing["at_k"][k]["ci_hi"] for k in ks]
    positions = np.arange(len(ks))
    axes.bar(positions, precision, color=SINGLE_COLOR,
             yerr=[np.array(precision) - lows, np.array(highs) - precision], capsize=4)
    axes.axhline(100 * stabilizing["base_rate"], color=CLASS_COLORS["destabilizing"], ls="--",
                 lw=1.5)
    for position, k in zip(positions, ks):
        axes.text(position, highs[list(ks).index(k)] + 1.0,
                  f"{stabilizing['at_k'][k]['hits']}/{k}", ha="center", fontsize=8)
    axes.set_xticks(positions, [f"top {k}" for k in ks])
    axes.set_ylabel("% truly stabilizing")
    axes.set_title(f"Useful as a filter: "
                   f"{stabilizing['at_k'][50]['enrichment']:.1f}× base rate at top 50", fontsize=10)

    figure.suptitle(
        f"05 · Single mutations: a weak classifier "
        f"(best AUC {max(values):.3f}) but a useful filter "
        f"({stabilizing['at_k'][50]['enrichment']:.1f}× enrichment in its top 50)",
        fontsize=11, y=1.04)
    figure.tight_layout()
    figure.savefig(plots / "summary.png", dpi=150, bbox_inches="tight")
    plt.close(figure)
    print("  plots/summary.png")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--step-dir", default=str(Path(__file__).resolve().parent))
    args = parser.parse_args()
    step = Path(args.step_dir)
    data, plots = step / "data", step / "plots"
    plots.mkdir(exist_ok=True)

    print("--- 1. the scored single mutations ---")
    rows, n_dropped = load_scored_singles(data / "scored_mutations.csv")
    print(f"scored singles            : {len(rows):,}")
    print(f"multi-substitution dropped: {n_dropped:,}  (this research is singles-only)")
    if not rows:
        print("FATAL: no scored single mutations found")
        return 1

    results = {}
    for band in BANDS:
        print(f"\n--- 2-3. neutral band ±{band} kcal/mol " + "-" * 40)
        results[str(band)] = {
            "n": len(rows),
            "per_class": auc_by_class(rows, band),
            "top_k": top_k_precision(rows, band),
        }

    print("\n--- 4. table ---")
    write_table(data, results, n_dropped)

    print("\n--- 5. figures ---")
    plot_auc(results, plots)
    plot_roc_curves(rows, plots)
    plot_score_by_class(rows, plots)
    plot_topk(results, plots)
    plot_summary(results, plots)
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
