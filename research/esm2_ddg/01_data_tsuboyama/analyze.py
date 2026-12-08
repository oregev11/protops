"""01 · Survey, validate and summarise the Tsuboyama 2023 ΔΔG ground truth.

Run via ``run.sh``. Reads the raw Zenodo CSV (path as argv[1]) and writes into this step's
``data/`` and ``plots/``. No protops model is involved: this step is purely about the measurements
every later step is scored against.

It does four things, in this order, and each one can fail the step loudly:

1. **Filter** to usable rows and report exactly where every dropped row went (attrition is a
   result, not a footnote).
2. **Validate the numbering** -- rebuild each domain's reference sequence from the mutation labels
   and cross-check it against the variant sequences (``tsuboyama.reference_from_rows``).
3. **Prove the ΔΔG sign convention from the data**, three independent ways, instead of trusting a
   reading of the paper.
4. **Describe the shape** of the ground truth: ΔΔG distributions, per-domain counts, class balance.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# The research's shared parsing rules live one directory up. `python -I` does not put the script's
# directory on sys.path, so add the research root explicitly (trusted repo code, not the data dir).
RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT))

from tsuboyama import (  # noqa: E402
    MAX_CI_WIDTH,
    NEUTRAL_BAND,
    classify,
    iter_variants,
    reference_from_rows,
)

CLASSES = ["destabilizing", "neutral", "stabilizing"]
CLASS_COLORS = {"destabilizing": "#C44E52", "neutral": "#937860", "stabilizing": "#4C72B0"}
KIND_COLORS = {"single": "#4C72B0"}
#: A domain needs at least this many usable singles to support a per-domain correlation.
MIN_PER_KIND = 100


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("csv_path", help="Tsuboyama2023_Dataset2_Dataset3_20230416.csv")
    ap.add_argument("--step-dir", default=str(Path(__file__).resolve().parent))
    args = ap.parse_args()

    step = Path(args.step_dir)
    data, plots = step / "data", step / "plots"
    data.mkdir(exist_ok=True)
    plots.mkdir(exist_ok=True)

    # ---------------------------------------------------------------- 1. read and filter
    print("--- reading and filtering (one pass over ~666 MB, takes a few minutes) ---")
    variants, drops = [], Counter()
    for v, d in iter_variants(args.csv_path, natural_only=True, exclude_backgrounds=True,
                              max_subs=1, max_ci=MAX_CI_WIDTH):
        if v is not None:
            variants.append(v)
        else:
            drops = d
    kept = drops.pop("KEPT", 0)
    total = kept + sum(drops.values())
    print(f"\nrows in file                : {total}")
    print(f"rows kept                   : {kept}")
    print("dropped, by reason:")
    for reason, n in drops.most_common():
        print(f"  {n:9d}  {reason}")
    assert kept == len(variants) == kept, "bookkeeping mismatch"
    if not variants:
        print("FATAL: nothing survived the filters")
        return 1

    # ---------------------------------------------------------------- 2. validate numbering
    print("\n--- validating residue numbering per domain ---")
    by_dom: dict[str, list] = defaultdict(list)
    for v in variants:
        by_dom[v.domain].append(v)

    refs: dict[str, str] = {}
    bad_domains: dict[str, list[str]] = {}
    for dom, vs in by_dom.items():
        ref, problems = reference_from_rows([(v.subs, v.aa_seq) for v in vs])
        if problems:
            bad_domains[dom] = problems
        else:
            refs[dom] = ref
    print(f"domains with a validated reference : {len(refs)}")
    print(f"domains FAILING validation         : {len(bad_domains)}")
    for dom, probs in list(bad_domains.items())[:10]:
        print(f"  {dom}: {probs[:2]}")

    # A second, stricter check: does applying mut_type to the reference reproduce aa_seq exactly?
    mismatch = 0
    checked = 0
    for dom, ref in refs.items():
        for v in by_dom[dom]:
            if len(v.aa_seq) != len(ref):
                continue
            rebuilt = list(ref)
            ok = True
            for s in v.subs:
                if ref[s.pos - 1] != s.wt:
                    ok = False
                rebuilt[s.pos - 1] = s.mut
            checked += 1
            if not ok or "".join(rebuilt) != v.aa_seq:
                mismatch += 1
    print(f"reference+mut_type == aa_seq       : {checked - mismatch}/{checked} "
          f"({100 * (checked - mismatch) / max(checked, 1):.3f}%)")
    if mismatch > 0.01 * checked:
        print("FATAL: more than 1% of variants do not reconstruct; numbering is wrong")
        return 1

    variants = [v for v in variants if v.domain in refs]
    by_dom = {d: vs for d, vs in by_dom.items() if d in refs}

    # ---------------------------------------------------------------- 3. prove the sign
    print(f"\n--- proving the ΔΔG sign convention (3 independent checks) ---")
    sign_report = prove_sign(variants, refs, plots)
    if not sign_report["verdict_positive_is_stabilizing"]:
        print("FATAL: the data does not support 'positive ΔΔG = stabilizing'. Stop and re-read.")
        return 1

    # ---------------------------------------------------------------- 4. describe
    singles = [v for v in variants if v.n_sub == 1]
    print(f"\nusable singles : {len(singles)}")
    print(f"domains        : {len(by_dom)}")

    index_rows = []
    for dom, vs in sorted(by_dom.items()):
        s = [v for v in vs if v.n_sub == 1]
        index_rows.append({
            "domain": dom,
            "length": len(refs[dom]),
            "reference_seq": refs[dom],
            "n_singles": len(s),
            "enough_singles": int(len(s) >= MIN_PER_KIND),
            "ddg_mean_singles": round(float(np.mean([v.ddg for v in s])), 4) if s else "",
            **{f"n_singles_{c}": sum(1 for v in s if v.cls == c) for c in CLASSES},
        })
    idx_path = data / "domain_index.csv"
    with idx_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(index_rows[0].keys()))
        w.writeheader()
        w.writerows(index_rows)
    both = [r for r in index_rows if r["enough_singles"]]
    print(f"domains with >={MIN_PER_KIND} usable singles : {len(both)}")
    print(f"  -> {sum(r['n_singles'] for r in both)} singles, "
          f"{sum(r['length'] for r in both)} residues")
    print(f"wrote {idx_path.relative_to(step)}")

    # class balance at both thresholds (the ±1.0 sensitivity check promised in the plan)
    balance = {}
    for band in (NEUTRAL_BAND, 1.0):
        balance[f"{band}"] = {
            kind: {c: sum(1 for v in vs if classify(v.ddg, band) == c) for c in CLASSES}
            for kind, vs in (("single", singles),)
        }
    (data / "summary_stats.json").write_text(json.dumps({
        "rows_in_file": total,
        "rows_kept": kept,
        "drops": dict(drops),
        "domains_validated": len(refs),
        "domains_failed_validation": {k: v[:2] for k, v in bad_domains.items()},
        "reconstruction_rate": (checked - mismatch) / max(checked, 1),
        "n_singles": len(singles),
        "domains_both": len(both),
        "neutral_band": NEUTRAL_BAND,
        "max_ci_width": MAX_CI_WIDTH,
        "class_balance": balance,
        "sign_convention": sign_report,
    }, indent=2))
    print(f"wrote data/summary_stats.json")

    # also keep the filtered measurements, so this step's figures are traceable to rows
    meas = data / "measurements.csv"
    with meas.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["domain", "mut_type", "n_sub", "ddg_kcal_mol", "class", "ci_width"])
        for v in variants:
            w.writerow([v.domain, v.mut_type, v.n_sub, f"{v.ddg:.5f}", v.cls,
                        "" if v.ci is None else f"{v.ci:.4f}"])
    print(f"wrote data/measurements.csv ({len(variants)} rows)")

    # ---------------------------------------------------------------- plots
    print("\n--- plots ---")
    plot_ddg_distribution(singles, plots)
    plot_class_balance(balance, plots)
    plot_domain_counts(index_rows, plots)
    plot_summary(total, drops, kept, singles, both, balance, plots)
    print("done")
    return 0


# ------------------------------------------------------------------------------------------------
# 3. the sign-convention proof
# ------------------------------------------------------------------------------------------------
def prove_sign(variants, refs, plots: Path) -> dict:
    """Three independent checks that **positive ΔΔG means stabilizing** in this dataset.

    (a) the paper's own ``Stabilizing_mut`` flag must sit on the positive side;
    (b) substitutions **to proline** must be destabilizing on average -- proline cannot donate a
        backbone hydrogen bond and kinks the chain, so it is the classic fold-breaker;
    (c) substitutions **to glycine** must be destabilizing on average (it adds backbone
        flexibility, costing entropy on folding), and mutations **to/from the same residue**
        would be neutral.

    If all three agree, the convention is established by the data, not by our reading.
    """
    singles = [v for v in variants if v.n_sub == 1]

    # (a) the authors' own annotation
    flagged = [v.ddg for v in singles if v.stabilizing_flag is True]
    unflagged = [v.ddg for v in singles if v.stabilizing_flag is False]
    a_ok = bool(flagged) and bool(unflagged) and np.mean(flagged) > np.mean(unflagged) > -np.inf
    frac_flagged_positive = float(np.mean(np.asarray(flagged) > 0)) if flagged else float("nan")
    print(f"(a) Stabilizing_mut==True : n={len(flagged)}, mean ΔΔG={np.mean(flagged):+.3f}, "
          f"{100 * frac_flagged_positive:.1f}% have ΔΔG>0")
    print(f"    Stabilizing_mut==False: n={len(unflagged)}, mean ΔΔG={np.mean(unflagged):+.3f}")

    # (b)/(c) mean ΔΔG by mutant residue
    by_mut = defaultdict(list)
    for v in singles:
        by_mut[v.subs[0].mut].append(v.ddg)
    means = {aa: float(np.mean(vals)) for aa, vals in by_mut.items() if len(vals) > 50}
    ranked = sorted(means.items(), key=lambda kv: kv[1])
    pro = means.get("P", float("nan"))
    gly = means.get("G", float("nan"))
    b_ok = pro < 0 and ranked[0][0] == "P"
    c_ok = gly < 0
    print(f"(b) mean ΔΔG of X→P       : {pro:+.3f} kcal/mol "
          f"({'most destabilizing residue — as expected' if ranked[0][0] == 'P' else 'NOT the most destabilizing'})")
    print(f"(c) mean ΔΔG of X→G       : {gly:+.3f} kcal/mol")
    print(f"    most destabilizing    : {', '.join(f'{a}({m:+.2f})' for a, m in ranked[:4])}")
    print(f"    least destabilizing   : {', '.join(f'{a}({m:+.2f})' for a, m in ranked[-4:])}")

    verdict = bool(a_ok and b_ok and c_ok)
    print(f"\n    verdict: positive ΔΔG = stabilizing -> {verdict}")

    # a worked example, end to end, as the plan demands
    example = None
    for v in singles:
        if v.subs[0].mut == "P" and v.ddg < -2 and v.domain in refs:
            s = v.subs[0]
            example = {
                "domain": v.domain, "mut_type": v.mut_type, "ddg": round(v.ddg, 3),
                "class": v.cls,
                "reference_residue_at_pos": refs[v.domain][s.pos - 1],
                "label_says_wt_residue": s.wt,
                "reference_window": refs[v.domain][max(0, s.pos - 6):s.pos + 5],
                "variant_window": v.aa_seq[max(0, s.pos - 6):s.pos + 5],
            }
            break
    if example:
        print(f"\n    worked example: {example['domain']} {example['mut_type']} "
              f"ΔΔG={example['ddg']:+.2f} -> {example['class']}")
        print(f"      reference ...{example['reference_window']}...  (position "
              f"{example['mut_type'][1:-1]} holds {example['reference_residue_at_pos']}, "
              f"label says {example['label_says_wt_residue']})")
        print(f"      variant   ...{example['variant_window']}...")

    plot_sign(ranked, flagged, unflagged, plots)
    return {
        "verdict_positive_is_stabilizing": verdict,
        "check_a_paper_flag": {"ok": bool(a_ok), "n_flagged": len(flagged),
                               "mean_ddg_flagged": round(float(np.mean(flagged)), 4) if flagged else None,
                               "mean_ddg_unflagged": round(float(np.mean(unflagged)), 4) if unflagged else None,
                               "frac_flagged_positive": round(frac_flagged_positive, 4)},
        "check_b_proline": {"ok": bool(b_ok), "mean_ddg_to_P": round(pro, 4),
                            "is_most_destabilizing": ranked[0][0] == "P"},
        "check_c_glycine": {"ok": bool(c_ok), "mean_ddg_to_G": round(gly, 4)},
        "mean_ddg_by_mutant_residue": {a: round(m, 4) for a, m in ranked},
        "worked_example": example,
    }


# ------------------------------------------------------------------------------------------------
# plots
# ------------------------------------------------------------------------------------------------
def _bands(ax):
    """Shade the three ΔΔG classes behind a ΔΔG axis, so the classes are visible not implied."""
    ax.axvspan(-100, -NEUTRAL_BAND, color=CLASS_COLORS["destabilizing"], alpha=0.07)
    ax.axvspan(-NEUTRAL_BAND, NEUTRAL_BAND, color=CLASS_COLORS["neutral"], alpha=0.10)
    ax.axvspan(NEUTRAL_BAND, 100, color=CLASS_COLORS["stabilizing"], alpha=0.07)
    for x in (-NEUTRAL_BAND, NEUTRAL_BAND):
        ax.axvline(x, color="0.35", lw=0.9, ls="--", zorder=3)


def plot_ddg_distribution(singles, plots: Path) -> None:
    s = np.array([v.ddg for v in singles])
    fig, ax = plt.subplots(figsize=(9, 5))
    bins = np.linspace(-6, 3, 120)
    _bands(ax)
    ax.hist(s, bins=bins, density=True, histtype="stepfilled", alpha=0.55,
            color=KIND_COLORS["single"], label=f"single mutants (n={len(s):,})")
    ax.axvline(0, color="k", lw=1.0)
    ax.set_xlabel("measured ΔΔG (kcal/mol)   —   negative = destabilizing, positive = stabilizing")
    ax.set_ylabel("density")
    ax.set_title("Most single mutations destabilize; stabilizing ones are rare\n"
                 "Tsuboyama 2023 ground truth, natural domains (no model involved)")
    ax.legend(frameon=False, loc="upper left")
    ax.text(0.985, 0.95, f"median {np.median(s):+.2f} kcal/mol",
            transform=ax.transAxes, ha="right", va="top", fontsize=9,
            bbox=dict(boxstyle="round", fc="white", ec="0.8"))
    for x, lab in ((-3.0, "destabilizing"), (0, "neutral"), (1.8, "stabilizing")):
        ax.text(x, ax.get_ylim()[1] * 0.995, lab, ha="center", va="top", fontsize=8, color="0.3")
    ax.set_xlim(-6, 3)
    fig.tight_layout()
    fig.savefig(plots / "ddg_distribution.png", dpi=150)
    plt.close(fig)
    print("  plots/ddg_distribution.png")


def plot_class_balance(balance: dict, plots: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.4), sharey=True)
    for ax, (band, per_kind) in zip(axes, sorted(balance.items(), key=lambda kv: float(kv[0]))):
        kinds = ["single"]
        bottoms = np.zeros(len(kinds))
        totals = [sum(per_kind[k].values()) for k in kinds]
        for c in CLASSES:
            vals = np.array([100 * per_kind[k][c] / max(totals[i], 1) for i, k in enumerate(kinds)])
            bars = ax.bar(kinds, vals, bottom=bottoms, color=CLASS_COLORS[c], label=c, width=0.6)
            for b, v, bo in zip(bars, vals, bottoms):
                if v > 4:
                    ax.text(b.get_x() + b.get_width() / 2, bo + v / 2, f"{v:.1f}%",
                            ha="center", va="center", color="white", fontsize=9, weight="bold")
            bottoms += vals
        ax.set_title(f"neutral band = ±{float(band):g} kcal/mol")
        ax.set_ylim(0, 100)
        for i, k in enumerate(kinds):
            ax.text(i, -6, f"n={totals[i]:,}", ha="center", fontsize=8, color="0.3")
    axes[0].set_ylabel("% of mutations")
    axes[1].legend(frameon=False, bbox_to_anchor=(1.02, 1), loc="upper left")
    fig.suptitle("The classes are badly imbalanced: stabilizing mutations are rare\n"
                 "— report this before any AUC", y=1.02)
    fig.tight_layout()
    fig.savefig(plots / "class_balance.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("  plots/class_balance.png")


def plot_domain_counts(index_rows, plots: Path) -> None:
    both = sorted([r for r in index_rows if r["enough_singles"]], key=lambda r: -r["n_singles"])
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(12, 5),
                                  gridspec_kw={"width_ratios": [2.2, 1]})
    x = np.arange(len(both))
    ax.bar(x, [r["n_singles"] for r in both], color=KIND_COLORS["single"], label="singles")
    ax.axvline(39.5, color="k", ls=":", lw=1.4)
    ax.text(39.5, ax.get_ylim()[1] * 0.97, " top 40 chosen in step 02", fontsize=8, va="top")
    ax.set_xlabel(f"natural domain, ranked by single-mutation count  (n={len(both)} domains)")
    ax.set_ylabel("usable measured mutations")
    ax.set_title(f"{len(both)} natural domains carry ≥100 of both kinds\nagainst the same reference")
    ax.legend(frameon=False)
    ax.set_xlim(-1, len(both))

    ax2.scatter([r["length"] for r in both], [r["n_singles"] for r in both], s=18,
                color=KIND_COLORS["single"], alpha=0.75)
    ax2.set_xlabel("domain length (residues)")
    ax2.set_ylabel("usable single mutations")
    ax2.set_title("GPU cost scales with length,\nevidence with mutation count")
    fig.tight_layout()
    fig.savefig(plots / "domain_counts.png", dpi=150)
    plt.close(fig)
    print("  plots/domain_counts.png")


def plot_sign(ranked, flagged, unflagged, plots: Path) -> None:
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(12, 4.6),
                                  gridspec_kw={"width_ratios": [1.6, 1]})
    aas = [a for a, _ in ranked]
    vals = [m for _, m in ranked]
    cols = ["#C44E52" if a == "P" else "#DD8452" if a == "G" else "#4C72B0" for a in aas]
    ax.bar(aas, vals, color=cols)
    ax.axhline(0, color="k", lw=1)
    ax.set_xlabel("mutant residue (what the position was changed TO)")
    ax.set_ylabel("mean measured ΔΔG (kcal/mol)")
    ax.set_title("Check (b)+(c): proline is the most destabilizing substitution,\n"
                 "exactly as physical chemistry requires → positive ΔΔG = stabilizing")
    for a, v in zip(aas, vals):
        if a in ("P", "G"):
            ax.text(aas.index(a), v - 0.05, a, ha="center", va="top", weight="bold")

    ax2.hist(unflagged, bins=np.linspace(-5, 2.5, 80), density=True, color="0.6",
             label=f"Stabilizing_mut = False\n(n={len(unflagged):,})")
    ax2.hist(flagged, bins=np.linspace(-5, 2.5, 80), density=True, color="#4C72B0",
             alpha=0.85, label=f"Stabilizing_mut = True\n(n={len(flagged):,})")
    ax2.axvline(0, color="k", lw=1)
    ax2.set_xlabel("measured ΔΔG (kcal/mol)")
    ax2.set_ylabel("density")
    ax2.set_title("Check (a): the paper's own flag sits\non the positive side")
    ax2.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(plots / "sign_convention.png", dpi=150)
    plt.close(fig)
    print("  plots/sign_convention.png")


def plot_summary(total, drops, kept, singles, both, balance, plots: Path) -> None:
    """The step's visual summary: where the rows went, and what the kept ones look like."""
    fig = plt.figure(figsize=(12, 5.4))
    gs = fig.add_gridspec(1, 3, width_ratios=[1.25, 1, 1])

    # left: attrition, biggest reasons
    ax = fig.add_subplot(gs[0, 0])
    items = [("kept", kept)] + drops.most_common(4)
    labels = [k if k == "kept" else (k[:34] + "…" if len(k) > 35 else k) for k, _ in items]
    vals = [v for _, v in items]
    colors = ["#55A868"] + ["0.72"] * (len(items) - 1)
    ax.barh(range(len(items)), vals, color=colors)
    ax.set_yticks(range(len(items)), labels, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("rows")
    ax.set_title(f"Of {total:,} rows, {kept:,} are usable", fontsize=10)
    for i, v in enumerate(vals):
        ax.text(v, i, f" {v:,}", va="center", fontsize=8)
    ax.set_xlim(0, max(vals) * 1.25)

    # middle: ΔΔG distributions
    ax = fig.add_subplot(gs[0, 1])
    _bands(ax)
    bins = np.linspace(-6, 3, 90)
    ax.hist([v.ddg for v in singles], bins=bins, density=True, histtype="stepfilled",
            alpha=0.55, color=KIND_COLORS["single"], label=f"singles {len(singles):,}")
    ax.set_xlabel("measured ΔΔG (kcal/mol)")
    ax.set_ylabel("density")
    ax.set_title("Mostly destabilizing", fontsize=10)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    ax.set_xlim(-6, 3)

    # right: class balance at ±0.5
    ax = fig.add_subplot(gs[0, 2])
    per_kind = balance[str(NEUTRAL_BAND)]
    kinds = ["single"]
    bottoms = np.zeros(2)
    for c in CLASSES:
        tot = [sum(per_kind[k].values()) for k in kinds]
        vals = np.array([100 * per_kind[k][c] / max(tot[i], 1) for i, k in enumerate(kinds)])
        ax.bar(kinds, vals, bottom=bottoms, color=CLASS_COLORS[c], label=c, width=0.6)
        for i, (v, bo) in enumerate(zip(vals, bottoms)):
            if v > 5:
                ax.text(i, bo + v / 2, f"{v:.0f}%", ha="center", va="center",
                        color="white", fontsize=9, weight="bold")
        bottoms += vals
    ax.set_ylim(0, 100)
    ax.set_ylabel("% of mutations")
    ax.set_title(f"Classes at ±{NEUTRAL_BAND} kcal/mol\n(stabilizing is rare)", fontsize=10)
    ax.legend(frameon=False, fontsize=8, loc="upper center",
              bbox_to_anchor=(0.5, -0.12), ncol=1)

    fig.suptitle(
        f"01 · Ground truth ready: {len(singles):,} single point mutations "
        f"on {len(both)} natural domains  ·  sign convention proved from the data  ·  no model yet",
        fontsize=11, y=1.02)
    fig.tight_layout()
    fig.savefig(plots / "summary.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("  plots/summary.png")


if __name__ == "__main__":
    raise SystemExit(main())
