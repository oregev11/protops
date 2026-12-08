"""03 · Join ESM-2 scores to measured ΔΔG and take a first look.

Run via ``run.sh`` after the protops runs have been downloaded.

The join: the results CSV protops writes carries ``sequence`` and ``esm2_mm`` but not the FASTA
header, so we rebuild each mutant's sequence from its domain's wild type plus its mutation label
and match on that. Distinct mutation sets always give distinct sequences, so the mapping is exact
-- and a mutant whose reconstructed sequence is missing from the results is reported, never
silently dropped.

Scope: **single point mutations only**. Rows with more than one substitution are
dropped by step 02 before anything is scored, so they never reach this join. An earlier revision
of this research also checked that a two-substitution mutant's ``esm2_mm`` is exactly the sum of
its two singles -- true by the definition of masked marginals, and verified -- but that check is a
statement about multi-substitution mutants and went with them.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT))

from ddg_stats import pearson, spearman  # noqa: E402
from tsuboyama import AA, NEUTRAL_BAND  # noqa: E402

KIND_COLORS = {"single": "#4C72B0"}
CLASS_COLORS = {"destabilizing": "#C44E52", "neutral": "#937860", "stabilizing": "#4C72B0"}


def apply_muts(wt: str, mut_type: str) -> str:
    """Rebuild a mutant's sequence: the wild type with its substitutions applied."""
    s = list(wt)
    for part in mut_type.split(":"):
        s[int(part[1:-1]) - 1] = part[-1]
    return "".join(s)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--step-dir", default=str(Path(__file__).resolve().parent))
    args = ap.parse_args()

    step = Path(args.step_dir)
    data, plots = step / "data", step / "plots"
    plots.mkdir(exist_ok=True)
    pick = step / ".." / "02_pick_domains" / "data"

    # ------------------------------------------------------------------ inputs
    wt: dict[str, str] = {}
    lines = (pick / "wildtypes.fasta").read_text().split("\n")
    for h, s in zip(lines[::2], lines[1::2]):
        if h.startswith(">"):
            wt[h[1:]] = s

    measured: dict[str, list[dict]] = defaultdict(list)
    for r in csv.DictReader((pick / "mutations.csv").open()):
        measured[r["domain"]].append(r)

    runs: dict[str, str] = {}
    for line in (data / "runs.tsv").read_text().splitlines():
        if line.strip():
            dom, run_id = line.split("\t")
            runs[dom] = run_id

    print(f"domains submitted : {len(runs)}")

    # ------------------------------------------------------------------ join
    joined: list[dict] = []
    per_domain_meta = []
    missing_total = 0
    for dom, run_id in sorted(runs.items()):
        path = data / f"{run_id}_{dom}_scores.csv"
        if not path.exists():
            print(f"  !! {dom} ({run_id}): no results file — skipped")
            continue
        seq2mm: dict[str, float] = {}
        for r in csv.DictReader(path.open()):
            if r.get("esm2_mm"):
                seq2mm[r["sequence"]] = float(r["esm2_mm"])
        miss = 0
        rows = []
        for m in measured[dom]:
            seq = apply_muts(wt[dom], m["mut_type"])
            mm = seq2mm.get(seq)
            if mm is None:
                miss += 1
                continue
            rows.append({
                "domain": dom, "run_id": run_id, "mut_type": m["mut_type"],
                "n_sub": int(m["n_sub"]), "positions": m["positions"],
                "mut_residues": m["mut_residues"],
                "ddg_kcal_mol": float(m["ddg_kcal_mol"]), "class": m["class"],
                "esm2_mm": mm,
            })
        missing_total += miss
        joined.extend(rows)
        s = [r for r in rows if r["n_sub"] == 1]
        per_domain_meta.append({
            "domain": dom, "run_id": run_id, "length": len(wt[dom]),
            "n_singles": len(s), "n_missing": miss,
            "spearman_singles": round(spearman([r["esm2_mm"] for r in s],
                                               [r["ddg_kcal_mol"] for r in s]), 4) if len(s) > 10 else "",
        })
        print(f"  {dom:6s} {run_id:7s} singles={len(s):5d} missing={miss}")

    if not joined:
        print("FATAL: nothing joined")
        return 1
    print(f"\njoined {len(joined)} scored mutations; {missing_total} measured mutants "
          f"had no score")

    # ------------------------------------------------------------------ write
    out = data / "scored_mutations.csv"
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(joined[0].keys()))
        w.writeheader()
        w.writerows(joined)
    with (data / "per_domain.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(per_domain_meta[0].keys()))
        w.writeheader()
        w.writerows(per_domain_meta)
    print(f"\nwrote data/scored_mutations.csv ({len(joined)} rows) and data/per_domain.csv")

    # ------------------------------------------------------------------ first look
    sing = [r for r in joined if r["n_sub"] == 1]
    overall = {}
    for label, rows in (("single", sing),):
        x = np.array([r["esm2_mm"] for r in rows])
        y = np.array([r["ddg_kcal_mol"] for r in rows])
        overall[label] = {"n": len(rows), "spearman": round(spearman(x, y), 4),
                          "pearson": round(pearson(x, y), 4)}
        print(f"  pooled {label:7s} n={len(rows):6d}  Spearman={overall[label]['spearman']:+.3f}"
              f"  Pearson={overall[label]['pearson']:+.3f}")

    (data / "step03_summary.json").write_text(json.dumps({
        "domains": len(per_domain_meta),
        "n_scored": len(joined),
        "n_missing": missing_total,
        "pooled": overall,
    }, indent=2))

    # ------------------------------------------------------------------ plots
    print("\n--- plots ---")
    plot_scores(sing, plots)
    hero = max(per_domain_meta, key=lambda m: m["n_singles"])["domain"]
    plot_position_map(hero, joined, wt[hero], plots)
    plot_summary(per_domain_meta, overall, sing, plots)
    print("done")
    return 0


def plot_scores(sing, plots: Path) -> None:
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(12, 4.8))
    bins = np.linspace(-20, 6, 90)
    ax.hist([r["esm2_mm"] for r in sing], bins=bins, density=True, histtype="stepfilled",
            alpha=0.55, color=KIND_COLORS["single"], label=f"singles (n={len(sing):,})")
    ax.axvline(0, color="k", lw=1)
    ax.set_xlabel("ESM-2 score esm2_mm   (negative = less natural than the wild type)")
    ax.set_ylabel("density")
    ax.set_title("What ESM-2 predicts")
    ax.legend(frameon=False)

    ax2.scatter([r["esm2_mm"] for r in sing], [r["ddg_kcal_mol"] for r in sing],
                s=2, alpha=0.10, color=KIND_COLORS["single"], rasterized=True)
    ax2.axhline(0, color="k", lw=0.8)
    ax2.axvline(0, color="k", lw=0.8)
    for y in (-NEUTRAL_BAND, NEUTRAL_BAND):
        ax2.axhline(y, color="0.4", ls="--", lw=0.8)
    ax2.set_xlabel("ESM-2 score esm2_mm  (prediction)")
    ax2.set_ylabel("measured ΔΔG (kcal/mol)  (truth)")
    ax2.set_title("Prediction against truth\n(step 04 quantifies this)")
    leg = ax2.legend(frameon=False, markerscale=6)
    for lh in leg.legend_handles:
        lh.set_alpha(1)
    ax2.set_xlim(-20, 6)
    ax2.set_ylim(-6, 3)
    fig.tight_layout()
    fig.savefig(plots / "score_distributions.png", dpi=150)
    plt.close(fig)
    print("  plots/score_distributions.png")


def plot_position_map(dom: str, joined, wtseq: str, plots: Path) -> None:
    """ESM-2's predicted effect per (position, mutant residue) — the twin of step 02's truth map."""
    L = len(wtseq)
    grid = np.full((len(AA), L), np.nan)
    truth = np.full((len(AA), L), np.nan)
    for r in joined:
        if r["domain"] != dom or r["n_sub"] != 1:
            continue
        pos = int(r["positions"])
        aa = r["mut_residues"]
        if aa in AA and 1 <= pos <= L:
            grid[AA.index(aa), pos - 1] = r["esm2_mm"]
            truth[AA.index(aa), pos - 1] = r["ddg_kcal_mol"]

    fig, axes = plt.subplots(3, 1, figsize=(13, 8.5), sharex=True,
                             gridspec_kw={"height_ratios": [3, 3, 1.4]})
    im0 = axes[0].imshow(grid, aspect="auto", cmap="RdBu", vmin=-8, vmax=8,
                         extent=[0.5, L + 0.5, len(AA) - 0.5, -0.5], interpolation="nearest")
    axes[0].set_yticks(range(len(AA)), list(AA), fontsize=7)
    axes[0].set_ylabel("mutant residue")
    axes[0].set_title(f"{dom}: ESM-2 prediction (esm2_mm) vs the measurement, same axes")
    fig.colorbar(im0, ax=axes[0], pad=0.01).set_label("ESM-2 esm2_mm")

    im1 = axes[1].imshow(truth, aspect="auto", cmap="RdBu", vmin=-2, vmax=2,
                         extent=[0.5, L + 0.5, len(AA) - 0.5, -0.5], interpolation="nearest")
    axes[1].set_yticks(range(len(AA)), list(AA), fontsize=7)
    axes[1].set_ylabel("mutant residue")
    fig.colorbar(im1, ax=axes[1], pad=0.01).set_label("measured ΔΔG (kcal/mol)")

    pm = np.nanmean(grid, axis=0)
    pt = np.nanmean(truth, axis=0)
    x = np.arange(1, L + 1)
    axes[2].plot(x, (pm - np.nanmean(pm)) / np.nanstd(pm), color="#4C72B0", lw=1.4,
                 label="ESM-2 (standardised)")
    axes[2].plot(x, (pt - np.nanmean(pt)) / np.nanstd(pt), color="#C44E52", lw=1.4,
                 label="measured (standardised)")
    axes[2].axhline(0, color="k", lw=0.7)
    axes[2].set_xlabel("residue position in the wild-type sequence")
    axes[2].set_ylabel("per-position\nmean (z)")
    rho = spearman(pm[~np.isnan(pm) & ~np.isnan(pt)], pt[~np.isnan(pm) & ~np.isnan(pt)])
    axes[2].legend(frameon=False, fontsize=8, ncol=2)
    axes[2].set_title(f"Per-position agreement: Spearman {rho:+.2f}", fontsize=9)
    axes[2].set_xlim(0.5, L + 0.5)
    fig.tight_layout()
    fig.savefig(plots / f"position_map_{dom}.png", dpi=150)
    plt.close(fig)
    print(f"  plots/position_map_{dom}.png")


def plot_summary(meta, overall, sing, plots: Path) -> None:
    fig = plt.figure(figsize=(12.5, 5.2))
    gs = fig.add_gridspec(1, 3, width_ratios=[1.1, 1.3, 1])

    ax = fig.add_subplot(gs[0, 0])
    ss = [m["spearman_singles"] for m in meta if m["spearman_singles"] != ""]
    parts = ax.violinplot([ss], showmeans=True)
    for pc in parts["bodies"]:
        pc.set_facecolor(KIND_COLORS["single"]); pc.set_alpha(0.65)
    ax.set_xticks([1], ["single mutations"])
    ax.set_ylabel("per-domain Spearman (ESM-2 vs measured ΔΔG)")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_title(f"Per-domain correlation\n({len(ss)} domains)", fontsize=10)
    ax.text(1, np.mean(ss), f" {np.mean(ss):+.2f}", fontsize=9, va="bottom")

    ax = fig.add_subplot(gs[0, 1])
    ax.scatter([r["esm2_mm"] for r in sing], [r["ddg_kcal_mol"] for r in sing],
               s=2, alpha=0.08, color=KIND_COLORS["single"], rasterized=True)
    ax.set_xlabel("ESM-2 esm2_mm")
    ax.set_ylabel("measured ΔΔG (kcal/mol)")
    ax.set_xlim(-20, 6); ax.set_ylim(-6, 3)
    ax.set_title("Prediction vs truth", fontsize=10)

    ax = fig.add_subplot(gs[0, 2])
    ax.axis("off")
    ax.text(0.0, 0.98,
            "in  →  run  →  out\n\n"
            f"{len(meta)} domains, one esm2 run each\n"
            "  mode=masked, wildtype=<domain>\n"
            "  T4 · g4dn.xlarge\n\n"
            f"{len(sing):,} single mutations scored\n\n"
            "pooled Spearman\n"
            f"  {overall['single']['spearman']:+.3f}\n\n"
            "→ step 04 decomposes this\n"
            "   into within- and\n"
            "   between-domain parts",
            va="top", ha="left", fontsize=9, family="monospace")

    fig.suptitle(f"03 · ESM-2 scored {len(sing):,} single mutations on {len(meta)} domains  ·  "
                 f"pooled ρ={overall['single']['spearman']:+.2f}", fontsize=11, y=1.02)
    fig.tight_layout()
    fig.savefig(plots / "summary.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("  plots/summary.png")


if __name__ == "__main__":
    raise SystemExit(main())
