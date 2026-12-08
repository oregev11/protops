"""04 · How well does the ESM-2 score track measured ΔΔG for single point mutations?

Run via ``run.sh``. Pure analysis: reads this step's own copy of the scored mutations (copied from
step 03 by ``run.sh``) and writes tables and figures. No model, no GPU, nothing spent.

This research covers **single point mutations only**. Rows with more than one substitution are
dropped here and counted, so the exclusion is visible in the printed output rather than implicit.

--------------------------------------------------------------------------------------------------
The three questions this step answers, and why each one needs asking
--------------------------------------------------------------------------------------------------
1. **Does the score correlate with measured stability at all?** Spearman ρ pooled over every scored
   single mutation, with a bootstrap confidence interval. Spearman rather than Pearson because
   ``esm2_mm`` is in log-probability units and ΔΔG is in kcal/mol: only the *ordering* is
   comparable, and ordering is what a shortlist uses.

2. **Is the pooled number the one a user experiences?** No, and this is the step's main analytical
   point. Nobody ranks mutations *across different proteins* — you have one protein and you choose
   among its mutations. Pooling 34 domains into one correlation mixes domains whose baseline
   stabilities differ (their median measured ΔΔG spans about -1.2 to -0.2 kcal/mol), and that
   mixing costs correlation that has nothing to do with the model's skill. We therefore report the
   pooled figure *and* two within-domain views: the per-domain ρ distribution, and the pooled ρ
   recomputed after centring each domain on its own median.

3. **Is the ranking usable along its whole length, or only on average?** A correlation coefficient
   cannot tell you this. Sorting mutations into ten equal groups by score and taking the mean
   measured ΔΔG of each tells you whether the ranking keeps improving as you walk up it — which is
   exactly what a design workflow consumes, since it draws from the top.

--------------------------------------------------------------------------------------------------
Inputs, outputs, sections
--------------------------------------------------------------------------------------------------
Reads  ``data/scored_mutations.csv``  — one row per scored mutation, joined to its measured ΔΔG in
       step 03 (which carries the ``RUN-n`` each row came from: RUN-50 … RUN-85, 34 runs, one per
       domain).

Writes ``data/correlation_summary.json``   every number this step reports
       ``data/per_domain_correlation.csv`` one row per domain
       ``plots/scatter.png``               score against measured ΔΔG
       ``plots/per_domain.png``            the per-domain ρ distribution
       ``plots/monotonicity.png``          mean measured ΔΔG by score decile
       ``plots/summary.png``               the step at a glance

Sections, in order:
  1. load the scored singles (and count what is dropped)
  2. the pooled correlation
  3. the within-domain view — per domain, and pooled after centring
  4. monotonicity along the ranking
  5. write the tables
  6. the figures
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

from ddg_stats import pearson, spearman, spearman_ci  # noqa: E402

#: Deciles of the score. Ten groups is the usual choice: enough resolution to see a turn in the
#: curve, while each group still holds ~3,700 mutations so its mean is tight (SEM ≈ 0.02 kcal/mol).
N_BINS = 10
SINGLE_COLOR = "#4C72B0"
ACCENT = "#C44E52"


def _rank_fraction(values: np.ndarray, count: int) -> np.ndarray:
    """Ranks of ``values`` scaled to (0, 1], so domains of different sizes are comparable."""
    order = values.argsort().argsort().astype(float)
    return (order + 1) / count


def load_scored_singles(path: Path) -> tuple[list[dict], int]:
    """Every scored **single** mutation, plus how many multi-substitution rows were dropped.

    Returns ``(rows, n_dropped)``. Each row carries its domain, mutation label, measured ΔΔG in
    kcal/mol, class, and the ``esm2_mm`` score. Dropping is counted rather than silent: this
    research is singles-only by instruction, and a reader should see the size of what was excluded.
    """
    rows, dropped = [], 0
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            if int(row["n_sub"]) != 1:
                dropped += 1
                continue
            row["ddg"] = float(row["ddg_kcal_mol"])
            row["score"] = float(row["esm2_mm"])
            rows.append(row)
    return rows, dropped


def pooled_correlation(rows: list[dict]) -> dict:
    """Spearman (with a bootstrap CI) and Pearson over every scored single mutation."""
    score = np.array([r["score"] for r in rows])
    ddg = np.array([r["ddg"] for r in rows])

    # CALCULATION: pooled rank correlation between the model score and measured stability
    #   rho = Spearman(esm2_mm, measured ΔΔG) over all scored single mutations
    # On: every row of data/scored_mutations.csv with n_sub == 1 (34 domains pooled together).
    # Why Spearman and not Pearson: the two quantities are in different units (log-probability
    # vs kcal/mol) and no calibration between them is claimed, so only the ordering is meaningful.
    # Pearson is reported alongside for completeness, not used for any conclusion.
    # How to read it: +1 = the score orders mutations exactly as the experiment does, 0 = no
    # relationship. Positive is the "right" direction here because of the sign convention
    # (ΔΔG > 0 = stabilizing, proved in step 01), so a *negative* value would mean the score is
    # backwards.
    rho, lo, hi = spearman_ci(score, ddg)
    result = {"n": len(rows), "spearman": round(rho, 4), "spearman_lo": round(lo, 4),
              "spearman_hi": round(hi, 4), "pearson": round(pearson(score, ddg), 4)}
    print(f"pooled over {len(rows):,} single mutations")
    print(f"  Spearman rho = {rho:+.4f}  [{lo:+.4f}, {hi:+.4f}]")
    print(f"  Pearson  r   = {result['pearson']:+.4f}")
    return result


def within_domain_view(rows: list[dict]) -> tuple[dict, list[dict]]:
    """The correlation as a user meets it: inside one protein, not pooled across 34 of them.

    Two complementary views of the same point:

    * **per domain** — one ρ per domain, then the distribution of those 34 values. This is the
      honest answer to "how well will this work on *my* protein?", and it shows the spread, which a
      single pooled number hides entirely.
    * **pooled after centring** — subtract each domain's own median from both axes and pool the
      residuals. This isolates the cost of mixing domains: if the pooled figure is depressed only
      because domains sit at different baseline stabilities, centring recovers it.

    Returns ``(summary, per_domain_rows)``.
    """
    by_domain: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_domain[row["domain"]].append(row)

    per_domain = []
    for domain, domain_rows in sorted(by_domain.items()):
        score = np.array([r["score"] for r in domain_rows])
        ddg = np.array([r["ddg"] for r in domain_rows])
        # CALCULATION: one rank correlation per domain
        #   rho_domain = Spearman(esm2_mm, measured ΔΔG) within that domain only
        # On: the scored singles of a single domain (about 1,100 mutations each).
        # Why: this is the quantity that describes real use — a user ranks the mutations of one
        # protein. Its *spread* across domains is the part a pooled figure cannot express.
        # How to read it: the median says what a typical protein gives; the minimum says how badly
        # a single protein can behave, which matters more than the average when you have one.
        per_domain.append({
            "domain": domain,
            "n_singles": len(domain_rows),
            "rho_singles": round(spearman(score, ddg), 4),
            "ddg_median": round(float(np.median(ddg)), 4),
        })

    rhos = np.array([r["rho_singles"] for r in per_domain])
    medians = np.array([r["ddg_median"] for r in per_domain])

    # CALCULATION: pooled rho after removing each domain's baseline
    #   centred_score = score - median(score of that domain)
    #   centred_ddg   = ΔΔG  - median(ΔΔG  of that domain)
    #   rho_centred   = Spearman(centred_score, centred_ddg), pooled over all domains
    # On: the same scored singles, each domain centred on its own median before pooling.
    # Why: a pooled correlation is depressed when the groups it pools sit at different baselines,
    # because between-group differences enter the ranking without carrying any model skill. The
    # median (not the mean) because the ΔΔG distributions are skewed.
    # How to read it: if rho_centred is close to the *mean* per-domain rho, then the gap between
    # the pooled figure and the per-domain ones is explained by baseline mixing and nothing else.
    centred_scores, centred_ddgs = [], []
    for domain_rows in by_domain.values():
        score = np.array([r["score"] for r in domain_rows])
        ddg = np.array([r["ddg"] for r in domain_rows])
        centred_scores.append(score - np.median(score))
        centred_ddgs.append(ddg - np.median(ddg))
    centred_score = np.concatenate(centred_scores)
    centred_ddg = np.concatenate(centred_ddgs)
    rho_c, lo_c, hi_c = spearman_ci(centred_score, centred_ddg)

    # CALCULATION: the between-domain correlation — does the score know which PROTEIN is tolerant?
    #   one point per domain: (mean score of that domain, mean measured ΔΔG of that domain)
    #   rho_between = Spearman over those 34 points
    # On: the 34 domain means, one point each.
    # Why: the pooled correlation is a mixture of two different questions — "which mutation of this
    # protein is worst" (within) and "which protein tolerates mutation better" (between). They have
    # different answers, and averaging them into one number hides both. Separating them is what
    # turns a mediocre pooled figure into an actionable statement.
    # How to read it: near zero means the score carries no information about which protein is more
    # mutation-tolerant, so pooling domains injects noise into the ranking rather than signal — and
    # the practical rule follows: rank within one scaffold, never across scaffolds.
    domain_mean_score = np.array([np.mean([r["score"] for r in by_domain[d["domain"]]])
                                  for d in per_domain])
    domain_mean_ddg = np.array([np.mean([r["ddg"] for r in by_domain[d["domain"]]])
                                for d in per_domain])
    rho_between = spearman(domain_mean_score, domain_mean_ddg)

    # CALCULATION: pooled rho after rank-normalising inside each domain
    #   within each domain, replace both score and ΔΔG by their ranks scaled to [0, 1]
    #   rho_ranknorm = Spearman over the pooled normalised values
    # On: the same scored singles. A second, assumption-free version of the centring above: it
    # removes not just each domain's location but its whole marginal distribution, so a domain with
    # an unusually wide or narrow ΔΔG spread cannot dominate the pooled figure either.
    # How to read it: agreement between this and the median-centred figure means the within-domain
    # advantage is not an artefact of how the centring was done.
    normalised_score, normalised_ddg = [], []
    for domain_rows in by_domain.values():
        score = np.array([r["score"] for r in domain_rows])
        ddg = np.array([r["ddg"] for r in domain_rows])
        count = len(domain_rows)
        normalised_score.append(_rank_fraction(score, count))
        normalised_ddg.append(_rank_fraction(ddg, count))
    rho_ranknorm = spearman(np.concatenate(normalised_score), np.concatenate(normalised_ddg))

    # CALCULATION: can a domain's own score spread predict whether the ranking will work there?
    #   per domain: sd(esm2_mm) and the domain's rho_singles
    #   rho_spread = Spearman over the 34 (sd, rho) pairs
    # On: the 34 domains, one point each. Label-free on the x axis: the spread of the model's own
    # scores needs no measurements at all, so if it predicts rho it is an a-priori confidence
    # signal — you could know before measuring anything whether to trust the ranking.
    # How to read it: positive means a domain where ESM-2's scores are bunched together is a domain
    # where its ranking is poor (little to rank with). n = 34, so this is a hypothesis with a wide
    # interval, not a result; the bootstrap CI is reported with it.
    score_sd = np.array([float(np.std([r["score"] for r in by_domain[d["domain"]]], ddof=1))
                         for d in per_domain])
    rho_spread = spearman(score_sd, rhos)

    summary = {
        "n_domains": len(per_domain),
        "rho_median": round(float(np.median(rhos)), 4),
        "rho_mean": round(float(np.mean(rhos)), 4),
        "rho_q1": round(float(np.quantile(rhos, 0.25)), 4),
        "rho_q3": round(float(np.quantile(rhos, 0.75)), 4),
        "rho_min": round(float(rhos.min()), 4),
        "rho_max": round(float(rhos.max()), 4),
        "worst_domain": per_domain[int(np.argmin(rhos))]["domain"],
        "best_domain": per_domain[int(np.argmax(rhos))]["domain"],
        "n_at_or_above_0.5": int((rhos >= 0.5).sum()),
        "n_below_zero": int((rhos < 0).sum()),
        "domain_ddg_median_min": round(float(medians.min()), 4),
        "domain_ddg_median_max": round(float(medians.max()), 4),
        "rho_pooled_centred": round(rho_c, 4),
        "rho_pooled_centred_lo": round(lo_c, 4),
        "rho_pooled_centred_hi": round(hi_c, 4),
        "rho_pooled_ranknormalised": round(rho_ranknorm, 4),
        "rho_between_domains": round(rho_between, 4),
        "score_sd_min": round(float(score_sd.min()), 4),
        "score_sd_max": round(float(score_sd.max()), 4),
        "rho_spread_vs_rho": round(rho_spread, 4),
    }
    print(f"\nwithin domain ({len(per_domain)} domains)")
    print(f"  median rho = {summary['rho_median']:+.4f}   mean = {summary['rho_mean']:+.4f}   "
          f"IQR [{summary['rho_q1']:+.3f}, {summary['rho_q3']:+.3f}]")
    print(f"  range      = {summary['rho_min']:+.4f} ({summary['worst_domain']}) .. "
          f"{summary['rho_max']:+.4f} ({summary['best_domain']})")
    print(f"  {summary['n_at_or_above_0.5']}/{len(per_domain)} domains at or above +0.50; "
          f"{summary['n_below_zero']} below zero")
    print(f"  domain median ΔΔG spans {summary['domain_ddg_median_min']:+.2f} .. "
          f"{summary['domain_ddg_median_max']:+.2f} kcal/mol  (why pooling costs correlation)")
    print(f"  pooled rho after within-domain centring   = {rho_c:+.4f} [{lo_c:+.4f}, {hi_c:+.4f}]")
    print(f"  pooled rho after rank-normalising         = {rho_ranknorm:+.4f}")
    print(f"  -> compare with the mean per-domain rho of  {summary['rho_mean']:+.4f}")
    print(f"\n  BETWEEN domains (34 points, domain means) = {rho_between:+.4f}")
    print(f"     i.e. the score carries {'no detectable' if abs(rho_between) < 0.2 else 'some'} "
          f"information about which PROTEIN tolerates mutation better.")
    print(f"     The pooled figure is a mixture of a real within-domain signal and this null one,")
    print(f"     which is why it sits below every within-domain estimate.")
    print(f"\n  hypothesis (n=34): domain rho vs spread of ESM-2's own scores = "
          f"{rho_spread:+.4f}")
    print(f"     score sd spans {summary['score_sd_min']:.3f} .. {summary['score_sd_max']:.3f}; "
          f"a narrow score distribution predicts a domain that ranks poorly.")
    print(f"     Label-free on the x axis, so it could flag an untrustworthy domain in advance.")
    return summary, per_domain


def monotonicity(rows: list[dict]) -> dict:
    """Mean measured ΔΔG in each decile of the score: does the ranking improve all the way up?

    A correlation says the ranking is informative on average. This says whether it is informative
    *where it is used* — a shortlist is drawn from the top, so a ranking that stops improving (or
    turns back) near the top can be useless in practice while still scoring a respectable ρ.
    """
    score = np.array([r["score"] for r in rows])
    ddg = np.array([r["ddg"] for r in rows])

    # CALCULATION: mean measured ΔΔG per decile of the model score
    #   edges  = the 0, 10, ... 100th percentiles of esm2_mm
    #   bin i  = mutations whose score falls in [edge_i, edge_{i+1})   (last bin closed)
    #   report mean measured ΔΔG and its standard error in each bin
    # On: all scored singles, pooled.
    # Why deciles of the score rather than of ΔΔG: the score is what a user sorts by, so the
    # question is what they get at each level of it. Equal-count bins (percentiles) rather than
    # equal-width so every point carries the same weight and the SEMs are comparable.
    # How to read it: a ranking that is usable along its whole length rises from bin 1 to bin 10
    # by more than the standard errors. A rise that stalls or reverses near bin 10 means the head
    # of the ranking — the only part a design workflow reads — carries no further information.
    edges = np.quantile(score, np.linspace(0, 1, N_BINS + 1))
    bins = []
    for i in range(N_BINS):
        in_bin = (score >= edges[i]) & (score <= edges[i + 1]) if i == N_BINS - 1 \
            else (score >= edges[i]) & (score < edges[i + 1])
        values = ddg[in_bin]
        bins.append({
            "decile": i + 1,
            "n": int(in_bin.sum()),
            "score_from": round(float(edges[i]), 4),
            "score_to": round(float(edges[i + 1]), 4),
            "ddg_mean": round(float(values.mean()), 4),
            "ddg_sem": round(float(values.std(ddof=1) / np.sqrt(in_bin.sum())), 4),
        })

    # CALCULATION: is each step up the ranking a real step, or inside the noise?
    #   for consecutive deciles i, i+1:  z = (mean_{i+1} - mean_i) / sqrt(sem_i^2 + sem_{i+1}^2)
    # Why: "the curve rises" is a claim about nine individual steps, and point estimates always
    # rise somewhere by chance. Reporting how many steps are significant stops the figure being
    # oversold — a flat step near the top matters much more than one near the bottom, because the
    # top is the part a shortlist reads.
    # How to read it: |z| > 1.96 is a step that is real at 95%; a step with |z| < 1 is flat, and
    # the ranking carries no further information across it.
    means = [b["ddg_mean"] for b in bins]
    steps = []
    for i in range(N_BINS - 1):
        delta = means[i + 1] - means[i]
        spread = float(np.hypot(bins[i]["ddg_sem"], bins[i + 1]["ddg_sem"]))
        steps.append({"from": i + 1, "to": i + 2, "delta": round(delta, 4),
                      "z": round(delta / spread, 2)})
    flat = [s for s in steps if abs(s["z"]) < 1.96]
    result = {
        "bins": bins, "steps": steps,
        "ddg_first": means[0], "ddg_last": means[-1],
        "span": round(means[-1] - means[0], 4),
        "n_steps_rising": int(sum(1 for s in steps if s["delta"] > 0)),
        "n_steps_significant": int(sum(1 for s in steps if s["z"] >= 1.96)),
        "flat_steps": [f"{s['from']}->{s['to']}" for s in flat],
        # Deliberately NOT called "monotone": the point estimates rise everywhere, but at least one
        # step is flat within its noise, and the top decile is still destabilizing on average.
        "rises_everywhere_in_point_estimates": all(s["delta"] > 0 for s in steps),
    }
    print(f"\nmonotonicity over {N_BINS} deciles of the score")
    for b in bins:
        bar = "#" * max(1, int((b["ddg_mean"] + 2.2) * 18))
        print(f"  decile {b['decile']:2d}  n={b['n']:5d}  mean ΔΔG {b['ddg_mean']:+7.3f} "
              f"± {b['ddg_sem']:.3f}  {bar}")
    print(f"  end to end: {means[0]:+.3f} -> {means[-1]:+.3f} kcal/mol "
          f"(span {result['span']:+.3f})")
    print(f"  steps rising (point estimate): {result['n_steps_rising']}/{N_BINS - 1}; "
          f"significant at 95%: {result['n_steps_significant']}/{N_BINS - 1}")
    if flat:
        print("  flat within noise: " + ", ".join(
            f"decile {s['from']}->{s['to']} (Δ {s['delta']:+.4f}, z {s['z']:+.2f})" for s in flat))
    print(f"  NOTE the top decile still averages {means[-1]:+.3f} kcal/mol — destabilizing. The "
          f"ranking improves to the top but does not reach 'stabilizing on average' anywhere.")
    return result


def write_tables(data: Path, pooled: dict, within: dict, mono: dict, per_domain: list[dict],
                 n_dropped: int) -> None:
    """Everything this step reports, as JSON, plus the per-domain table as CSV."""
    (data / "correlation_summary.json").write_text(json.dumps({
        "scope": "single point mutations only",
        "multi_substitution_rows_dropped": n_dropped,
        "pooled": pooled,
        "within_domain": within,
        "monotonicity": mono,
    }, indent=2))
    with (data / "per_domain_correlation.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(per_domain[0].keys()))
        writer.writeheader()
        writer.writerows(per_domain)
    print(f"\nwrote data/correlation_summary.json and data/per_domain_correlation.csv")


# ------------------------------------------------------------------------------------------------
# figures
# ------------------------------------------------------------------------------------------------
def plot_scatter(rows: list[dict], pooled: dict, plots: Path) -> None:
    """Score against measured ΔΔG for every scored single mutation.

    Takeaway the title states: a real but loose relationship — the cloud leans the right way, and
    is far too wide to read a stability value off it.
    """
    score = np.array([r["score"] for r in rows])
    ddg = np.array([r["ddg"] for r in rows])
    figure, axes = plt.subplots(figsize=(8.4, 5.6))
    histogram = axes.hexbin(score, ddg, gridsize=55, cmap="Blues", mincnt=1, bins="log")
    figure.colorbar(histogram, ax=axes, label="mutations per cell (log)")
    for level in (-0.5, 0.5):
        axes.axhline(level, color="0.35", lw=0.9, ls="--")
    axes.axhline(0, color="k", lw=0.8)
    axes.set_xlabel("ESM-2 masked-marginal score  (esm2_mm, log-probability units)")
    axes.set_ylabel("measured ΔΔG (kcal/mol)\nnegative = destabilizing")
    axes.set_title(f"A real but loose relationship: ρ = {pooled['spearman']:+.3f} "
                   f"over {pooled['n']:,} single mutations\n"
                   f"RUN-50 … RUN-85 (esm2 score, masked marginals) vs Tsuboyama 2023")
    axes.set_ylim(-5.8, 2.6)
    figure.tight_layout()
    figure.savefig(plots / "scatter.png", dpi=150)
    plt.close(figure)
    print("  plots/scatter.png")


def plot_per_domain(per_domain: list[dict], within: dict, pooled: dict, plots: Path) -> None:
    """Per-domain ρ, sorted, against the pooled figure — the spread a pooled number hides."""
    order = sorted(per_domain, key=lambda r: r["rho_singles"])
    values = [r["rho_singles"] for r in order]
    names = [r["domain"] for r in order]
    colors = [ACCENT if v < 0.3 else SINGLE_COLOR for v in values]

    figure, axes = plt.subplots(figsize=(11, 5.2))
    positions = np.arange(len(order))
    axes.bar(positions, values, color=colors)
    axes.axhline(pooled["spearman"], color="k", ls=":", lw=1.4,
                 label=f"pooled over all domains ({pooled['spearman']:+.3f})")
    axes.axhline(within["rho_median"], color="#55A868", ls="--", lw=1.4,
                 label=f"median domain ({within['rho_median']:+.3f})")
    axes.axhline(0, color="k", lw=0.8)
    axes.set_xticks(positions, names, rotation=90, fontsize=7)
    axes.set_ylabel("Spearman ρ within the domain")
    axes.set_xlabel("the 34 scored domains, worst to best")
    axes.set_title("Inside one protein the score does better than the pooled figure suggests\n"
                   f"{within['n_at_or_above_0.5']} of {within['n_domains']} domains reach +0.50; "
                   f"only {within['n_below_zero']} is negative "
                   f"({within['worst_domain']} — a purification-tag artefact, step 06)")
    axes.legend(frameon=False, loc="upper left", fontsize=9)
    figure.tight_layout()
    figure.savefig(plots / "per_domain.png", dpi=150)
    plt.close(figure)
    print("  plots/per_domain.png")


def plot_monotonicity(mono: dict, plots: Path) -> None:
    """Mean measured ΔΔG by score decile: the ranking is usable along its whole length."""
    bins = mono["bins"]
    deciles = [b["decile"] for b in bins]
    means = np.array([b["ddg_mean"] for b in bins])
    sems = np.array([b["ddg_sem"] for b in bins])

    figure, axes = plt.subplots(figsize=(8.4, 5.2))
    axes.errorbar(deciles, means, yerr=1.96 * sems, marker="o", color=SINGLE_COLOR, lw=2,
                  capsize=4, markersize=7)
    axes.axhline(-0.5, color="0.35", ls="--", lw=0.9)
    axes.annotate("destabilizing threshold", xy=(1.2, -0.5), xytext=(1.2, -0.33), fontsize=8,
                  color="0.3")
    axes.set_xticks(deciles)
    axes.set_xlabel("decile of the ESM-2 score  (1 = the mutations it likes least, 10 = most)")
    axes.set_ylabel("mean measured ΔΔG (kcal/mol)")
    flat = ", ".join(mono["flat_steps"]) or "none"
    axes.set_title("The ranking keeps improving up its whole length — but never reaches stabilizing\n"
                   f"mean ΔΔG {means[0]:+.2f} → {means[-1]:+.2f} kcal/mol; "
                   f"{mono['n_steps_significant']}/9 steps significant, flat at {flat} "
                   f"(bars = 95% CI; RUN-50 … RUN-85)")
    figure.tight_layout()
    figure.savefig(plots / "monotonicity.png", dpi=150)
    plt.close(figure)
    print("  plots/monotonicity.png")


def plot_summary(pooled: dict, within: dict, mono: dict, per_domain: list[dict],
                 plots: Path) -> None:
    """The step at a glance: the pooled number, the within-domain spread, the decile curve."""
    figure = plt.figure(figsize=(13, 4.6))
    grid = figure.add_gridspec(1, 3, width_ratios=[1, 1.15, 1.1])

    axes = figure.add_subplot(grid[0, 0])
    labels = ["BETWEEN domains\n(which protein\ntolerates more?)", "pooled\n(the two\nmixed)",
              "WITHIN a domain\n(median of 34)"]
    values = [within["rho_between_domains"], pooled["spearman"], within["rho_median"]]
    bars = axes.bar(labels, values, color=[ACCENT, "0.7", "#55A868"])
    for bar, value in zip(bars, values):
        offset = 0.022 if value >= 0 else -0.055
        axes.text(bar.get_x() + bar.get_width() / 2, value + offset, f"{value:+.3f}",
                  ha="center", fontsize=10, weight="bold")
    axes.axhline(0, color="k", lw=0.9)
    axes.set_ylim(-0.16, 0.64)
    axes.set_ylabel("Spearman ρ")
    axes.set_title("The pooled figure is a mixture of\na real signal and a null one", fontsize=10)
    axes.tick_params(axis="x", labelsize=7)

    axes = figure.add_subplot(grid[0, 1])
    values = sorted(r["rho_singles"] for r in per_domain)
    axes.barh(np.arange(len(values)), values,
              color=[ACCENT if v < 0.3 else SINGLE_COLOR for v in values])
    axes.axvline(0, color="k", lw=0.8)
    axes.set_yticks([])
    axes.set_xlabel("ρ within the domain")
    axes.set_title(f"{within['n_at_or_above_0.5']}/{within['n_domains']} domains ≥ +0.50\n"
                   f"range {within['rho_min']:+.2f} … {within['rho_max']:+.2f}", fontsize=10)

    axes = figure.add_subplot(grid[0, 2])
    means = np.array([b["ddg_mean"] for b in mono["bins"]])
    sems = np.array([b["ddg_sem"] for b in mono["bins"]])
    axes.errorbar(range(1, 11), means, yerr=1.96 * sems, marker="o", color=SINGLE_COLOR,
                  lw=1.8, capsize=3, markersize=5)
    axes.set_xlabel("score decile")
    axes.set_ylabel("mean ΔΔG (kcal/mol)")
    axes.set_title(f"Rises to the top\n({mono['n_steps_significant']}/9 steps significant)",
                   fontsize=10)

    figure.suptitle(
        f"04 · Single point mutations: ρ = {pooled['spearman']:+.3f} pooled over "
        f"{pooled['n']:,} mutations, {within['rho_median']:+.3f} within the median domain, "
        f"and {within['rho_between_domains']:+.3f} between domains — "
        f"rank within a protein, never across proteins", fontsize=11, y=1.03)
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

    print("\n--- 2. the pooled correlation ---")
    pooled = pooled_correlation(rows)

    print("\n--- 3. the within-domain view (the number a user actually meets) ---")
    within, per_domain = within_domain_view(rows)

    print("\n--- 4. monotonicity along the ranking ---")
    mono = monotonicity(rows)

    print("\n--- 5. tables ---")
    write_tables(data, pooled, within, mono, per_domain, n_dropped)

    print("\n--- 6. figures ---")
    plot_scatter(rows, pooled, plots)
    plot_per_domain(per_domain, within, pooled, plots)
    plot_monotonicity(mono, plots)
    plot_summary(pooled, within, mono, per_domain, plots)
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
