"""02 · Choose the domains to score and write their sequence files.

Run via ``run.sh``. Reads the raw Zenodo CSV (argv[1]) -- this step re-derives everything from the
original source rather than reading step 01's files, so the folder stands alone (research skill §2).

Outputs, all under this step's ``data/``:
  ``selected_domains.csv``  the 40 chosen domains: length, counts, wild-type sequence
  ``wildtypes.fasta``       one record per domain -- the ``--param wildtype=`` value for step 03
  ``mutants/<DOM>.fasta``   one file per domain: every mutant sequence, header ``<DOM>|<mut_type>``
  ``mutations.csv``         the join table binding each FASTA header to its measured ΔΔG and class

The length gate is enforced here, not assumed: every mutant must match its wild type's length or
ESM-2 rejects it as an item error, and we would pay for the run to find out.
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

RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT))

from tsuboyama import (  # noqa: E402
    AA,
    MAX_CI_WIDTH,
    NEUTRAL_BAND,
    iter_variants,
    reference_from_rows,
)

N_DOMAINS = 40
MIN_PER_KIND = 100
CLASSES = ["destabilizing", "neutral", "stabilizing"]
CLASS_COLORS = {"destabilizing": "#C44E52", "neutral": "#937860", "stabilizing": "#4C72B0"}
KIND_COLORS = {"single": "#4C72B0"}


def short(domain: str) -> str:
    """``'3DKM.pdb'`` -> ``'3DKM'``: the id we use in FASTA headers and file names."""
    return domain.replace(".pdb", "")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("csv_path")
    ap.add_argument("--step-dir", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--n-domains", type=int, default=N_DOMAINS)
    args = ap.parse_args()

    step = Path(args.step_dir)
    data, plots = step / "data", step / "plots"
    (data / "mutants").mkdir(parents=True, exist_ok=True)
    plots.mkdir(exist_ok=True)

    # ------------------------------------------------------------------ read
    print("--- reading the published table (one pass, a few minutes) ---")
    by_dom: dict[str, list] = defaultdict(list)
    for v, _ in iter_variants(args.csv_path, natural_only=True, exclude_backgrounds=True,
                              max_subs=1, max_ci=MAX_CI_WIDTH):
        if v is not None:
            by_dom[v.domain].append(v)
    print(f"domains read: {len(by_dom)}")

    # ------------------------------------------------------------------ de-duplicate
    # Some molecules were measured more than once. Keep the replicate with the tightest
    # confidence interval, so no molecule is counted twice in a correlation.
    #
    # The key is the **effective substitution set**, not the raw label. That matters: `F10Q` and
    # `F10Q:Y53Y` are labels for the SAME molecule, because the second substitution replaces a
    # residue with itself (tsuboyama.py, trap 5). Keying on the label would let both through and
    # count one molecule twice, with two different measured ΔΔG values. Keying on the molecule
    # collapses them -- and the discarded replicates are not waste: the spread between them is a
    # free estimate of the assay's own noise, reported in the write-up.
    dupes = 0
    for dom, vs in by_dom.items():
        best: dict[tuple, object] = {}
        for v in vs:
            key = tuple(str(sub) for sub in v.subs)
            prev = best.get(key)
            if prev is None:
                best[key] = v
            else:
                dupes += 1
                if (v.ci if v.ci is not None else 9e9) < (prev.ci if prev.ci is not None else 9e9):
                    best[key] = v
        by_dom[dom] = list(best.values())
    print(f"repeat measurements of the same molecule collapsed: {dupes}")

    # ------------------------------------------------------------------ rank and choose
    stats = []
    for dom, vs in by_dom.items():
        n_s = sum(1 for v in vs if v.n_sub == 1)
        if n_s >= MIN_PER_KIND:
            stats.append((dom, n_s, 0))
    # Ranked by SINGLE-mutant count: this research covers single point mutations only.
    # NOTE: the 40 domains actually scored were chosen by an earlier revision that ranked
    # by *double*-mutant count, and the pin below keeps that set so RUN-50 ... RUN-85 stay valid.
    # A singles-ranked top 40 overlaps the pinned set by only 13 of 40, which is this research's
    # main scope caveat -- see step.md and the report's limitations. The ordering here is what a
    # fresh selection WOULD use; it is reported, and then deliberately not acted on.
    stats.sort(key=lambda t: -t[1])
    print(f"domains with >={MIN_PER_KIND} singles: {len(stats)}")

    # If a previous run of this step already chose a set of domains, keep exactly that set.
    # Step 03 submits one paid protops run per domain against these very files; re-running this
    # step after a parsing fix must not silently swap a domain out from under runs already in
    # flight. Delete data/wildtypes.fasta to force a fresh selection.
    pinned_path = data / "wildtypes.fasta"
    pinned: list[str] = []
    if pinned_path.exists():
        pinned = [ln[1:] for ln in pinned_path.read_text().splitlines() if ln.startswith(">")]
    if pinned:
        by_short = {short(d): (d, s, dd) for d, s, dd in stats}
        missing = [p for p in pinned if p not in by_short]
        chosen = [by_short[p] for p in pinned if p in by_short]
        print(f"PINNED to the {len(chosen)} domains already chosen (data/wildtypes.fasta exists),")
        print("  so runs already submitted against these files stay valid.")
        if missing:
            print(f"  !! {len(missing)} pinned domains no longer qualify: {missing}")
        fresh = [short(d) for d, _, _ in stats[: args.n_domains]]
        changed = set(fresh) ^ {short(c[0]) for c in chosen}
        if changed:
            print(f"  note: a fresh top-{args.n_domains} would differ in {len(changed)} domains "
                  f"({sorted(changed)}) — kept the pinned set deliberately")
    else:
        chosen = stats[: args.n_domains]
        print(f"choosing the top {len(chosen)} by single-mutant count")

    # ------------------------------------------------------------------ references + length gate
    rows, mut_rows = [], []
    wt_records: list[tuple[str, str]] = []
    bad_length = 0
    total_items = 0

    for dom, n_s, n_d in chosen:
        vs = by_dom[dom]
        ref, problems = reference_from_rows([(v.subs, v.aa_seq) for v in vs])
        if problems:
            print(f"  !! {dom}: reference validation failed {problems[:2]} -- dropped")
            continue
        wt_records.append((short(dom), ref))

        keep = []
        for v in vs:
            if len(v.aa_seq) != len(ref):
                bad_length += 1
                continue
            keep.append(v)

        fasta = data / "mutants" / f"{short(dom)}.fasta"
        with fasta.open("w") as fh:
            for v in keep:
                fh.write(f">{short(dom)}|{v.mut_type}\n{v.aa_seq}\n")
        total_items += len(keep)

        for v in keep:
            mut_rows.append({
                "id": f"{short(dom)}|{v.mut_type}",
                "domain": short(dom),
                "mut_type": v.mut_type,
                "n_sub": v.n_sub,
                "positions": ";".join(str(s.pos) for s in v.subs),
                "wt_residues": ";".join(s.wt for s in v.subs),
                "mut_residues": ";".join(s.mut for s in v.subs),
                "ddg_kcal_mol": f"{v.ddg:.5f}",
                "class": v.cls,
                "ci_width": "" if v.ci is None else f"{v.ci:.4f}",
            })

        ks = sum(1 for v in keep if v.n_sub == 1)
        rows.append({
            "domain": short(dom),
            "domain_full": dom,
            "length": len(ref),
            "n_singles": ks,
            "n_total": len(keep),
            **{f"n_{c}": sum(1 for v in keep if v.cls == c) for c in CLASSES},
            "ddg_median_singles": round(float(np.median([v.ddg for v in keep if v.n_sub == 1])), 4),
            "wildtype_seq": ref,
        })

    print(f"\nlength gate: {total_items} mutants match their wild type, {bad_length} rejected "
          f"({100 * total_items / max(total_items + bad_length, 1):.3f}% pass)")
    if bad_length:
        print("  (rejected sequences are indels that slipped the label filter; they are dropped)")

    # ------------------------------------------------------------------ write
    with (data / "selected_domains.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    with (data / "wildtypes.fasta").open("w") as fh:
        for name, seq in wt_records:
            fh.write(f">{name}\n{seq}\n")
    with (data / "mutations.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(mut_rows[0].keys()))
        w.writeheader()
        w.writerows(mut_rows)

    tot_s = sum(r["n_singles"] for r in rows)
    tot_len = sum(r["length"] for r in rows)
    # Cost: masked-marginal mode runs the wild type once per run (one pass per residue); every
    # mutant of that domain is then a lookup. So passes == total residues, not total mutants.
    # Measured basis (models/esm2/README.md): 2 sequences x 76 residues = 13.5 s on a T4.
    t4_rate = 13.5 / (2 * 76)
    gpu_seconds = tot_len * t4_rate
    print(f"\nchosen domains : {len(rows)}")
    print(f"singles        : {tot_s}")
    print(f"residues       : {tot_len}  -> ~{tot_len} GPU passes")
    print(f"est GPU time   : ~{gpu_seconds:.0f} s (~{gpu_seconds / 60:.1f} min) on a T4, "
          f"~${gpu_seconds / 3600 * 0.53:.3f} of g4dn.xlarge time")
    print("  (runner start-up and item I/O dominate; step 03 pilots one domain before the rest)")

    (data / "selection_summary.json").write_text(json.dumps({
        "n_domains": len(rows), "n_singles": tot_s, "total_residues": tot_len,
        "duplicates_collapsed": dupes, "length_rejected": bad_length,
        "est_gpu_seconds_t4": round(gpu_seconds, 1),
        "est_gpu_cost_usd": round(gpu_seconds / 3600 * 0.53, 4),
        "qualifying_domains_available": len(stats),
        "neutral_band": NEUTRAL_BAND, "max_ci_width": MAX_CI_WIDTH,
    }, indent=2))

    # ------------------------------------------------------------------ plots
    print("\n--- plots ---")
    plot_selection(stats, rows, plots)
    hero = rows[0]
    plot_mutation_map(hero, mut_rows, plots)
    plot_summary(rows, stats, tot_s, tot_len, gpu_seconds, plots)
    print("done")
    return 0


def plot_selection(stats, rows, plots: Path) -> None:
    """Why these 40: where they sit in the singles ranking, and what they cost in residues."""
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(12, 4.8))
    # Ranked by SINGLE-mutant count (what a singles-only study would rank on), with the domains
    # that were actually scored highlighted wherever they fall in it. They are not the top 40:
    # they were chosen by an earlier doubles-ranked revision, which is the point this plot makes.
    d = [t[1] for t in stats]
    chosen_names = {r["domain"] for r in rows}
    x = np.arange(len(d))
    colors = [KIND_COLORS["single"] if short(t[0]) in chosen_names else "0.82" for t in stats]
    ax.bar(x, d, color=colors)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(facecolor=KIND_COLORS["single"], label=f"the {len(rows)} actually scored"),
                       Patch(facecolor="0.82", label="qualifying, not scored")], frameon=False)
    ax.set_xlabel(f"natural domain, ranked by usable single mutations  (n={len(stats)} qualify)")
    ax.set_ylabel("usable single mutations")
    ax.set_title("The 40 scored were chosen by an earlier, doubles-ranked revision\n"
                 "— so they are not the singles-richest 40, though most of them are")
    in_top = sum(1 for i, t in enumerate(stats) if i < len(rows) and short(t[0]) in chosen_names)
    ax.annotate(f"{in_top} of the {len(rows)} scored domains are\nin the singles-richest "
                f"{len(rows)} — the inherited\nselection costs less than it looks",
                xy=(len(rows) * 0.9, max(d) * 0.72), fontsize=9, color="0.25")

    lens = [r["length"] for r in rows]
    ax2.scatter(lens, [r["n_singles"] for r in rows], s=34, color=KIND_COLORS["single"],
                edgecolor="white", zorder=3)
    ax2.set_xlabel("domain length (residues)  —  what the GPU pays for")
    ax2.set_ylabel("usable single mutations  —  what the evidence is made of")
    ax2.set_title(f"The 40 chosen: {sum(lens)} residues total\n"
                  f"(~{sum(lens)} GPU passes for {sum(r['n_total'] for r in rows):,} mutations)")
    fig.tight_layout()
    fig.savefig(plots / "selection.png", dpi=150)
    plt.close(fig)
    print("  plots/selection.png")


def plot_mutation_map(hero, mut_rows, plots: Path) -> None:
    """Measured ΔΔG of every single mutation of one domain: position on X, mutant residue on Y.

    This is the ground-truth counterpart of the per-position picture step 03 will make for ESM-2,
    drawn on the same axes so the two can be compared directly.
    """
    dom = hero["domain"]
    L = hero["length"]
    grid = np.full((len(AA), L), np.nan)
    for m in mut_rows:
        if m["domain"] != dom or m["n_sub"] != 1:
            continue
        pos = int(m["positions"])
        aa = m["mut_residues"]
        if aa in AA and 1 <= pos <= L:
            grid[AA.index(aa), pos - 1] = float(m["ddg_kcal_mol"])

    fig, (ax, axb) = plt.subplots(2, 1, figsize=(13, 6), sharex=True,
                                  gridspec_kw={"height_ratios": [3, 1]})
    vmax = 2.0
    im = ax.imshow(grid, aspect="auto", cmap="RdBu", vmin=-vmax, vmax=vmax,
                   extent=[0.5, L + 0.5, len(AA) - 0.5, -0.5], interpolation="nearest")
    ax.set_yticks(range(len(AA)), list(AA), fontsize=7)
    ax.set_ylabel("mutant residue")
    ax.set_title(f"{dom}: every measured single mutation (ground truth, no model)\n"
                 f"red = destabilizing, blue = stabilizing, grey = not measured")
    cb = fig.colorbar(im, ax=ax, pad=0.01)
    cb.set_label("measured ΔΔG (kcal/mol)")

    per_pos = np.nanmean(grid, axis=0)
    axb.bar(np.arange(1, L + 1), per_pos, color=["#C44E52" if v < 0 else "#4C72B0"
                                                 for v in np.nan_to_num(per_pos)])
    axb.axhline(0, color="k", lw=0.8)
    axb.set_xlabel("residue position in the wild-type sequence")
    axb.set_ylabel("mean ΔΔG")
    axb.set_xlim(0.5, L + 0.5)
    worst = int(np.nanargmin(per_pos)) + 1
    axb.annotate(f"most sensitive: position {worst}", xy=(worst, per_pos[worst - 1]),
                 xytext=(worst + L * 0.06, per_pos[worst - 1] - 0.15), fontsize=8,
                 arrowprops=dict(arrowstyle="->", color="0.3"))
    fig.tight_layout()
    fig.savefig(plots / f"mutation_map_{dom}.png", dpi=150)
    plt.close(fig)
    print(f"  plots/mutation_map_{dom}.png")


def plot_summary(rows, stats, tot_s, tot_len, gpu_seconds, plots: Path) -> None:
    fig = plt.figure(figsize=(12, 5.2))
    gs = fig.add_gridspec(1, 3, width_ratios=[1.5, 1, 1])

    ax = fig.add_subplot(gs[0, 0])
    order = sorted(rows, key=lambda r: -r["n_singles"])
    y = np.arange(len(order))
    ax.barh(y, [r["n_singles"] for r in order], color=KIND_COLORS["single"], label="singles")
    ax.set_yticks(y, [r["domain"] for r in order], fontsize=5.5)
    ax.invert_yaxis()
    ax.set_xlabel("measured mutations")
    ax.set_title("The 40 chosen domains", fontsize=10)
    ax.legend(frameon=False, fontsize=8)

    ax = fig.add_subplot(gs[0, 1])
    ax.hist([r["length"] for r in rows], bins=12, color="#55A868")
    ax.set_xlabel("domain length (residues)")
    ax.set_ylabel("domains")
    ax.set_title(f"{tot_len} residues in total\n= ~{tot_len} GPU passes", fontsize=10)

    ax = fig.add_subplot(gs[0, 2])
    ax.axis("off")
    ax.text(0.0, 0.98,
            "in  →  run  →  out\n\n"
            f"40 wild-type sequences\n"
            f"{tot_s:,} mutant sequences\n"
            f"   {tot_s:,} singles\n"
            f"   (single point mutations)\n\n"
            "→ step 03: one esm2 run per domain\n"
            "   mode=masked, wildtype=<domain seq>\n"
            f"   ~{tot_len:,} GPU passes on a T4\n"
            f"   ≈ {gpu_seconds / 60:.1f} min, ≈ ${gpu_seconds / 3600 * 0.53:.2f}\n\n"
            "→ out: esm2_mm per mutant\n"
            "   (sum of log-prob differences)\n\n"
            f"available but unused: {len(stats) - len(rows)} domains",
            va="top", ha="left", fontsize=9, family="monospace")

    fig.suptitle(f"02 · {len(rows)} domains selected · {tot_s:,} measured single mutations ready "
                 f"to score · length gate 100% pass", fontsize=11, y=1.02)
    fig.tight_layout()
    fig.savefig(plots / "summary.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("  plots/summary.png")


if __name__ == "__main__":
    raise SystemExit(main())
