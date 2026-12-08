"""07 · How much of ESM-2's error is purification tags?

Run via ``run.sh``. Pure analysis -- no model, no GPU, no money.

Step 06 folded two domains and found something it was not looking for. In 2MCH, the five
residues ESM-2 was most wrong about were positions 1-5, and all five sit inside a
seven-residue **His-tag**: ``HHHHHGS``. That is not part of the protein. It is sequence a
molecular biologist adds so the protein can be pulled out of a cell extract on a nickel
column, and it holds up no structure at all.

ESM-2 scores how *natural* a sequence looks. ``HHHHH`` is one of the most recognisable
motifs in the protein databases it was trained on, so it defends those positions hard. The
proteolysis measurement, meanwhile, sees a floppy tail that contributes nothing to folding
stability, and reports ~0 kcal/mol for mutating it. Prediction and measurement are not
disagreeing about biology; they are answering two different questions about a piece of
sequence that should never have been scored for stability in the first place.

That makes it an *artefact*, and an artefact is the one kind of error you are allowed to
remove -- provided you say exactly what you removed, how you found it, and what the numbers
were before. This step does that for all 34 scored domains:

1. **Find every tag, not just the ones we tripped over.** A regex sweep over all 34 wild-type
   sequences for the standard motifs (poly-histidine, the TEV protease site and its remnants,
   Gly-Ser linkers), reported in full -- including the near-misses that were judged *not* to
   be tags, so the reader can disagree with the call.
2. **Recompute the headline correlations with tag-touching mutations dropped**, for singles
   with bootstrap CIs, pooled and per domain. Single point mutations only.
3. **Report the honest size of the effect.** If three domains out of 34 move the pooled number
   by a rounding error, the right conclusion is that step 04's headline stands and this was a
   local artefact -- not that the research needed rescuing.

A mutation is dropped if its substituted position lands in a tag, because
``esm2_mm`` of that mutation is a log-probability read at that very position (step 03 confirmed this to
0.000e+00): one tagged substitution poisons the whole sum.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ddg_stats import spearman, spearman_ci  # noqa: E402

# --------------------------------------------------------------------------------------
# The tag calls.
#
# Each entry is (first_position, last_position, what_it_is), 1-based and inclusive, in the
# same numbering as the `positions` column of the scored table (step 01 verified that
# numbering against the paper's own mutation strings at 100.000%).
#
# These three are the only calls made. The regex sweep below prints every motif hit in all
# 34 domains so that anything left out is visible rather than silent.
# --------------------------------------------------------------------------------------
TAGS: dict[str, tuple[int, int, str]] = {
    "2MCH": (1, 7, "HHHHHGS -- a His-tag (binds a nickel column) plus a Gly-Ser linker"),
    "3DKM": (1, 6, "NLYFQG -- the remnant TEV protease leaves behind when it cuts the tag off"),
    "4G3O": (1, 4, "YFQG -- the same TEV remnant, trimmed shorter"),
}

# Motifs worth flagging. A hit is not automatically a tag; the sweep exists so the reader can
# check the judgement, which is why the near-misses are printed too.
SWEEP = [
    ("poly-His (>=4 H near the N-term)", r"^.{0,3}(HHHH+)"),
    ("poly-His (>=4 H anywhere)", r"(HHHH+)"),
    ("TEV site / remnant (N-term)", r"^.{0,2}(E?NLYFQ|YFQG|LYFQ)"),
    ("Gly-Ser linker (>=2 GS, N-term)", r"^.{0,3}((GS){2,}|(SG){2,}|S{2}GG)"),
    ("thrombin site LVPR/GS", r"(LVPRGS)"),
    ("Strep-tag WSHPQFEK", r"(WSHPQFEK)"),
    ("FLAG DYKDDDDK", r"(DYKDDDDK)"),
]


def read_fasta(path: Path) -> dict[str, str]:
    """Read a FASTA into {name: sequence}."""
    seqs: dict[str, str] = {}
    name = None
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith(">"):
            name = line[1:].split()[0]
            seqs[name] = ""
        elif name:
            seqs[name] += line
    return seqs


def read_scored(path: Path) -> list[dict]:
    """Read step 03's scored table, parsing the fields this step needs."""
    rows = []
    with path.open() as fh:
        for r in csv.DictReader(fh):
            rows.append(
                {
                    "domain": r["domain"],
                    "n_sub": int(r["n_sub"]),
                    "positions": [int(p) for p in r["positions"].split(";")],
                    "ddg": float(r["ddg_kcal_mol"]),
                    "esm2": float(r["esm2_mm"]),
                }
            )
    return rows


def sweep(seqs: dict[str, str], domains: list[str]) -> list[dict]:
    """Report every tag-motif hit in every scored domain, tag or not."""
    print("--- motif sweep over all %d scored domains -----------------------------" % len(domains))
    found = []
    for d in domains:
        s = seqs[d]
        hits = []
        for label, pat in SWEEP:
            m = re.search(pat, s)
            if m:
                hits.append((label, m.group(0), m.start() + 1))
        if hits:
            called = d in TAGS
            mark = "CALLED A TAG" if called else "seen, NOT called a tag"
            print(f"    {d}  {s[:16]}...  [{mark}]")
            for label, text, at in hits:
                print(f"        {label}: {text!r} at position {at}")
            found.append({"domain": d, "hits": [h[0] for h in hits], "called_tag": called})
    clean = len(domains) - len(found)
    print(f"    {clean} of {len(domains)} domains show no tag motif at all")
    print()
    return found


def partition(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split rows into (tag-free, tag-touching)."""
    keep, drop = [], []
    for r in rows:
        tag = TAGS.get(r["domain"])
        if tag and any(tag[0] <= p <= tag[1] for p in r["positions"]):
            drop.append(r)
        else:
            keep.append(r)
    return keep, drop


def rho_of(rows: list[dict], n_sub: int, ci: bool = True) -> tuple[int, float, float, float]:
    """(n, rho, lo, hi) over the rows with this many substitutions.

    ``ci=False`` returns NaN bounds and skips the bootstrap. That matters: the bootstrap is
    the expensive part (hundreds of resamples over tens of thousands of rows), and the
    per-domain table below calls this 4x34 times where only the four pooled numbers are
    quoted with an interval. With ``ci=True`` everywhere this step takes over 15 minutes;
    with it off for the per-domain loop it takes seconds.
    """
    sub = [r for r in rows if r["n_sub"] == n_sub]
    nan = float("nan")
    if len(sub) < 10:
        return len(sub), nan, nan, nan
    x = np.array([r["esm2"] for r in sub])
    y = np.array([r["ddg"] for r in sub])
    if not ci:
        return len(sub), spearman(x, y), nan, nan
    rho, lo, hi = spearman_ci(x, y)
    return len(sub), rho, lo, hi


def plot_pooled(before: dict, after: dict, plots: Path) -> None:
    """Headline rho before and after dropping tag-touching mutations."""
    fig, ax = plt.subplots(figsize=(7.4, 4.6))
    labels = ["all 34 domains\n(single point mutations)"]
    xs = np.arange(len(labels))
    w = 0.36
    b = [before["singles"][1]]
    a = [after["singles"][1]]
    berr = [
        [before["singles"][1] - before["singles"][2]],
        [before["singles"][3] - before["singles"][1]],
    ]
    aerr = [
        [after["singles"][1] - after["singles"][2]],
        [after["singles"][3] - after["singles"][1]],
    ]
    ax.bar(xs - w / 2, b, w, yerr=berr, capsize=5, color="#9aa7b5", label="all mutations (step 04)")
    ax.bar(xs + w / 2, a, w, yerr=aerr, capsize=5, color="#2f6f9f", label="tag-touching dropped")
    for i, (bv, av) in enumerate(zip(b, a)):
        ax.text(i - w / 2, bv + 0.012, f"{bv:+.3f}", ha="center", fontsize=9)
        ax.text(i + w / 2, av + 0.012, f"{av:+.3f}", ha="center", fontsize=9)
    ax.set_xticks(xs)
    ax.set_xticklabels(labels)
    ax.set_ylabel("Spearman ρ (ESM-2 score vs measured ΔΔG)")
    ax.set_ylim(0, max(b + a) * 1.22)
    ax.legend(loc="upper right", fontsize=9)
    ax.set_title(
        "Dropping purification tags barely moves the pooled numbers\n"
        "3 of 34 domains carry a tag; bars are bootstrap 95% CIs",
        fontsize=11,
    )
    fig.tight_layout()
    fig.savefig(plots / "pooled_before_after.png", dpi=150)
    plt.close(fig)


def plot_tagged_domains(per_dom: list[dict], plots: Path) -> None:
    """Per-domain rho before/after, for the three tagged domains only."""
    tagged = [d for d in per_dom if d["domain"] in TAGS]
    fig, ax = plt.subplots(figsize=(8.0, 4.6))
    xs = np.arange(len(tagged))
    w = 0.2
    series = [
        ("singles, all", [d["rho_s_before"] for d in tagged], "#cdd5de"),
        ("singles, tag-free", [d["rho_s_after"] for d in tagged], "#2f6f9f"),
    ]
    for k, (label, vals, color) in enumerate(series):
        off = (k - 1.5) * w
        ax.bar(xs + off, vals, w, color=color, label=label)
        for x, v in zip(xs, vals):
            if not np.isnan(v):
                ax.text(
                    x + off,
                    v + (0.02 if v >= 0 else -0.05),
                    f"{v:+.2f}",
                    ha="center",
                    fontsize=7.5,
                )
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(xs)
    ax.set_xticklabels([f"{d['domain']}\n{TAGS[d['domain']][2].split(' --')[0]}" for d in tagged])
    ax.set_ylabel("Spearman ρ within the domain")
    ax.legend(fontsize=8, ncol=2)
    ax.set_title(
        "The three tagged domains, before and after dropping tag-touching mutations",
        fontsize=11,
    )
    fig.tight_layout()
    fig.savefig(plots / "tagged_domains.png", dpi=150)
    plt.close(fig)


def plot_tag_scatter(drop: list[dict], keep: list[dict], plots: Path) -> None:
    """What the dropped mutations actually looked like: ESM-2 hostile, measurement indifferent."""
    fig, ax = plt.subplots(figsize=(7.2, 5.2))
    ks = [r for r in keep if r["n_sub"] == 1]
    ds = [r for r in drop if r["n_sub"] == 1]
    ax.scatter(
        [r["esm2"] for r in ks],
        [r["ddg"] for r in ks],
        s=4,
        alpha=0.12,
        color="#9aa7b5",
        label=f"singles elsewhere (n={len(ks):,})",
    )
    ax.scatter(
        [r["esm2"] for r in ds],
        [r["ddg"] for r in ds],
        s=26,
        alpha=0.85,
        color="#c0392b",
        edgecolor="k",
        linewidth=0.3,
        label=f"singles inside a tag (n={len(ds):,})",
    )
    ax.axhline(0, color="k", lw=0.7, ls=":")
    ax.axhspan(-0.5, 0.5, color="#2f6f9f", alpha=0.06)
    ax.set_xlabel("ESM-2 masked-marginal score  (negative = looks unnatural)")
    ax.set_ylabel("measured ΔΔG, kcal/mol  (paper's sign: positive = stabilizing)")
    mddg = float(np.mean([r["ddg"] for r in ds])) if ds else float("nan")
    mesm = float(np.mean([r["esm2"] for r in ds])) if ds else float("nan")
    ax.set_title(
        "Tag mutations: ESM-2 calls them unnatural, the measurement shrugs\n"
        f"mean inside a tag — ESM-2 {mesm:+.2f}, measured ΔΔG {mddg:+.2f} kcal/mol "
        "(shaded band = neutral)",
        fontsize=10.5,
    )
    ax.legend(loc="lower right", fontsize=9, markerscale=2)
    fig.tight_layout()
    fig.savefig(plots / "tag_mutations_scatter.png", dpi=150)
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--step-dir", required=True, type=Path)
    args = ap.parse_args()
    data = args.step_dir / "data"
    plots = args.step_dir / "plots"
    plots.mkdir(parents=True, exist_ok=True)

    all_rows = read_scored(data / "scored_mutations.csv")
    rows = [r for r in all_rows if r["n_sub"] == 1]
    n_multi = len(all_rows) - len(rows)
    seqs = read_fasta(data / "wildtypes.fasta")
    domains = sorted({r["domain"] for r in rows})
    print(f"    {len(rows):,} scored SINGLE mutations over {len(domains)} domains")
    print(f"    ({n_multi:,} multi-substitution rows dropped: singles-only research)")
    print()

    sweep_hits = sweep(seqs, domains)

    print("--- the tag calls ------------------------------------------------------")
    for d, (a, b, what) in TAGS.items():
        print(f"    {d}  positions {a}-{b}  {seqs[d][a - 1 : b]!r}")
        print(f"        {what}")
    print()

    keep, drop = partition(rows)
    print("--- what gets dropped --------------------------------------------------")
    print(f"    dropped {len(drop):,} of {len(rows):,} mutations ({100 * len(drop) / len(rows):.2f}%)")
    for n_sub, name in ((1, "singles"),):
        dn = len([r for r in drop if r["n_sub"] == n_sub])
        tn = len([r for r in rows if r["n_sub"] == n_sub])
        print(f"      {name:<8} {dn:,} of {tn:,} ({100 * dn / tn:.2f}%)")
    if drop:
        ds = [r for r in drop if r["n_sub"] == 1]
        if ds:
            print(
                f"    tag singles: mean ESM-2 {np.mean([r['esm2'] for r in ds]):+.2f}, "
                f"mean measured ΔΔG {np.mean([r['ddg'] for r in ds]):+.2f} kcal/mol "
                f"(n={len(ds)})"
            )
            frac = np.mean([abs(r["ddg"]) < 0.5 for r in ds])
            print(f"    {100 * frac:.1f}% of tag singles are measured *neutral* (|ΔΔG| < 0.5)")
    print()

    print("--- pooled correlations ------------------------------------------------")
    before = {"singles": rho_of(rows, 1)}
    after = {"singles": rho_of(keep, 1)}
    print(f"    {'':<10} {'n':>8}  {'rho':>7}   95% CI            Δρ")
    for k in ("singles",):
        nb, rb, lb, hb = before[k]
        na, ra, la, ha = after[k]
        print(f"    {k + ', all':<16} {nb:>8,}  {rb:+.3f}   [{lb:+.3f},{hb:+.3f}]")
        print(
            f"    {k + ', tag-free':<16} {na:>8,}  {ra:+.3f}   [{la:+.3f},{ha:+.3f}]"
            f"   {ra - rb:+.4f}"
        )
    print()

    print("--- per domain ---------------------------------------------------------")
    per_dom = []
    for d in domains:
        dr = [r for r in rows if r["domain"] == d]
        dk = [r for r in keep if r["domain"] == d]
        rec = {
            "domain": d,
            "tagged": d in TAGS,
            "n_before": len(dr),
            "n_after": len(dk),
            "rho_s_before": rho_of(dr, 1, ci=False)[1],
            "rho_s_after": rho_of(dk, 1, ci=False)[1],
        }
        per_dom.append(rec)
    hdr = f"    {'domain':<8} {'tag':>4} {'rho all':>9} {'rho tag-free':>13} {'move':>8}"
    print(hdr)
    for rec in per_dom:
        if not rec["tagged"]:
            continue
        print(
            f"    {rec['domain']:<8} {'yes':>4} {rec['rho_s_before']:>+9.3f} "
            f"{rec['rho_s_after']:>+13.3f} {rec['rho_s_after'] - rec['rho_s_before']:>+8.3f}"
        )
    print("    (untagged domains are unchanged by construction; full table in data/)")
    print()

    # The one number that decides what this step concludes.
    moved_s = after["singles"][1] - before["singles"][1]
    print("--- verdict ------------------------------------------------------------")
    print(f"    pooled ρ moves {moved_s:+.4f}")
    if abs(moved_s) < 0.01:
        print("    => step 04's headline stands; the tags were a LOCAL artefact, not a")
        print("       pooled one. The finding is about the two or three domains that")
        print("       carry a tag, and about the practice of scoring tagged sequences.")
    else:
        print("    => the tags move the pooled number materially; step 04's headline")
        print("       needs restating with the tag-free numbers as primary.")
    print()

    with (data / "per_domain_tagfree.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(per_dom[0].keys()))
        w.writeheader()
        w.writerows(per_dom)
    summary = {
        "n_mutations": len(rows),
        "n_domains": len(domains),
        "tags": {d: {"from": a, "to": b, "what": what} for d, (a, b, what) in TAGS.items()},
        "sweep_hits": sweep_hits,
        "n_dropped": len(drop),
        "n_dropped_singles": len([r for r in drop if r["n_sub"] == 1]),
        "pooled": {
            "singles": {"all": before["singles"], "tag_free": after["singles"]},
        },
        "delta_rho_singles": moved_s,
    }
    (data / "tag_summary.json").write_text(json.dumps(summary, indent=2))
    print("    wrote data/per_domain_tagfree.csv, data/tag_summary.json")

    plot_pooled(before, after, plots)
    plot_tagged_domains(per_dom, plots)
    plot_tag_scatter(drop, keep, plots)
    print("    wrote plots/pooled_before_after.png, plots/tagged_domains.png,")
    print("          plots/tag_mutations_scatter.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
