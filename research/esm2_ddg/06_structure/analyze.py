"""06 · Where on the protein is ESM-2 right, and where is it wrong?

Run via ``run.sh``. Reads this step's own ``data/`` only.

Steps 04 and 05 said *how much* ESM-2 agrees with measured stability. They cannot say *where*: a
domain-level Spearman of +0.64 is compatible with "uniformly mediocre everywhere" and with "perfect
in the core, backwards on the surface", which are very different statements about the model.

This step collapses the per-mutation table to a **per-position** one -- for each residue, the mean
measured ddG over all substitutions tried there, and the mean ESM-2 score -- and paints both onto
the folded structure.

Two domains, deliberately: the best-behaved one (3DKM, singles rho = +0.641) and a failing one
(2MCH, singles rho = -0.113). Without the failing control, any pattern seen in the good domain
would be unfalsifiable.

Burial is computed as the C-alpha neighbour count within 10 A -- a simple, dependency-free proxy
for "how buried is this residue" (a real solvent-accessibility calculation would need DSSP, which
is not in the Pipfile). High count = buried core, low = exposed surface.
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
from Bio.PDB import PDBParser
from Bio.PDB.Polypeptide import three_to_index, index_to_one

RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT))
from ddg_stats import spearman  # noqa: E402

# Domains this step folds, with the one-line reason each is here.
DOMAINS = {
    "3DKM": "ESM-2 works here (singles rho = +0.641)",
    "2MCH": "ESM-2 fails here (singles rho = -0.113)",
}
BURIAL_RADIUS = 10.0          # angstrom, for the C-alpha neighbour count
MIN_MUTS_FOR_RHO = 8          # per-position rho is meaningless on a handful of points

# Purification tags left on the construct. These are NOT part of the native fold: they are there so
# the protein could be made and purified. They matter because ESM-2 scores how *natural* a sequence
# looks, and a tag is a highly recognisable motif -- so the model can defend it strongly while the
# experiment says mutating it changes nothing. Of the 40 chosen domains only three carry one
# (2MCH, 3DKM, 4G3O), so this is a contained effect, not a flaw in the whole dataset.
TAGS = {
    "3DKM": (1, 6, "NLYFQG — the remnant left behind when TEV protease cuts off the tag"),
    "2MCH": (1, 7, "HHHHHGS — a His-tag (binds a nickel column) plus a Gly-Ser linker"),
}


def pdb_sequence(path: Path) -> tuple[str, list[int], np.ndarray]:
    """Return (one-letter sequence, residue numbers, CA coordinates) of the first chain."""
    chain = next(PDBParser(QUIET=True).get_structure("s", str(path))[0].get_chains())
    seq, nums, xyz = [], [], []
    for res in chain:
        if "CA" not in res:
            continue
        try:
            seq.append(index_to_one(three_to_index(res.get_resname())))
        except (KeyError, IndexError):
            continue
        nums.append(res.id[1])
        xyz.append(res["CA"].get_coord())
    return "".join(seq), nums, np.array(xyz)


def burial(xyz: np.ndarray) -> np.ndarray:
    """C-alpha neighbours within BURIAL_RADIUS (excluding self): a crude core/surface proxy."""
    d = np.linalg.norm(xyz[:, None, :] - xyz[None, :, :], axis=-1)
    return ((d < BURIAL_RADIUS).sum(axis=1) - 1).astype(float)


def write_bfactor_pdb(src: Path, dst: Path, per_res: dict[int, float], default: float) -> None:
    """Copy a PDB, replacing the B-factor column with our own per-residue value.

    Lets the reader open the structure in PyMOL/Mol* and colour by the quantity themselves.
    """
    out = []
    for line in src.read_text().splitlines():
        if line.startswith(("ATOM", "HETATM")) and len(line) >= 66:
            v = per_res.get(int(line[22:26]), default)
            line = f"{line[:60]}{v:6.2f}{line[66:]}"
        out.append(line)
    dst.write_text("\n".join(out) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--step-dir", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--run-id", default="RUN-?")
    args = ap.parse_args()
    step = Path(args.step_dir)
    data, plots, pymol_dir = step / "data", step / "plots", step / "pymol"
    for d in (plots, pymol_dir):
        d.mkdir(exist_ok=True)

    # ---------------------------------------------------------------- the measured table
    rows = [r for r in csv.DictReader((data / "scored_mutations.csv").open())
            if r["domain"] in DOMAINS and r["n_sub"] == "1"]
    per_dom: dict[str, dict[int, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        per_dom[r["domain"]][int(r["positions"])].append(
            (float(r["ddg_kcal_mol"]), float(r["esm2_mm"])))
    print(f"loaded {len(rows)} single mutants on {len(per_dom)} domains")

    # ---------------------------------------------------------------- match structures to domains
    wt = {}
    name = None
    for line in (data / "wildtypes.fasta").read_text().splitlines():
        if line.startswith(">"):
            name = line[1:].strip()
        elif name:
            wt[name] = line.strip()
    structures = sorted((data / "structures").glob("*.pdb")) + \
        sorted((data / "structures").glob("*.cif"))
    if not structures:
        print("  !! no structures in data/structures — did run.sh download them?")
        return 1

    matched: dict[str, Path] = {}
    for path in structures:
        seq, _, _ = pdb_sequence(path)
        for dom, s in wt.items():
            # The folded model must be the wild type we submitted; match on sequence, not filename,
            # because structures are saved as STR-n.pdb with no domain name in it.
            if seq == s:
                matched[dom] = path
    for dom in DOMAINS:
        print(f"  {dom}: {matched.get(dom, '!! NOT MATCHED')}")
    if len(matched) != len(DOMAINS):
        print("  !! could not match every domain to a structure; aborting")
        return 1

    # ---------------------------------------------------------------- fold confidence
    # pLDDT is ESMFold's own confidence, 0-100. Below ~70 the model is not to be trusted
    # geometrically, which bears directly on any burial number computed from it.
    plddt, ptm = {}, {}
    mpath = data / "fold_metrics.csv"
    if mpath.exists():
        for r in csv.DictReader(mpath.open()):
            for dom, s in wt.items():
                if r.get("sequence") == s:
                    plddt[dom] = float(r["esmfold_plddt_mean"])
                    ptm[dom] = float(r["esmfold_ptm"])
    else:
        print("  (no fold_metrics.csv — pLDDT unavailable)")

    summary = {}
    for dom, path in matched.items():
        seq, nums, xyz = pdb_sequence(path)
        bur = burial(xyz)
        pos_meas, pos_pred, pos_rho, pos_n, pos_bur, keep = [], [], [], [], [], []
        for i, num in enumerate(nums):
            muts = per_dom[dom].get(num, [])
            if not muts:
                continue
            dd = np.array([m[0] for m in muts])
            mm = np.array([m[1] for m in muts])
            keep.append(num)
            pos_meas.append(dd.mean())
            pos_pred.append(mm.mean())
            pos_n.append(len(muts))
            pos_bur.append(bur[i])
            pos_rho.append(spearman(mm, dd) if len(muts) >= MIN_MUTS_FOR_RHO else np.nan)
        pos_meas = np.array(pos_meas); pos_pred = np.array(pos_pred)
        pos_rho = np.array(pos_rho); pos_bur = np.array(pos_bur)
        keep = np.array(keep)

        rho_profile = spearman(pos_pred, pos_meas)
        rho_bur_meas = spearman(pos_bur, pos_meas)
        rho_bur_pred = spearman(pos_bur, pos_pred)
        ok = ~np.isnan(pos_rho)
        print(f"\n  {dom}: {len(keep)} positions with data, {int(np.sum(pos_n))} mutations")
        pl, pt = plddt.get(dom, float("nan")), ptm.get(dom, float("nan"))
        warn = ("   <-- LOW: this model is unreliable, treat its burial numbers with suspicion"
                if pl < 70 else "")
        print(f"    fold confidence: pLDDT {pl:.1f}, pTM {pt:.2f}{warn}")
        print(f"    per-POSITION rho (mean ESM-2 vs mean measured) = {rho_profile:+.3f}")
        print(f"    burial vs measured ddG  = {rho_bur_meas:+.3f}   "
              f"(negative = buried positions are more destabilizing, as expected)")
        print(f"    burial vs ESM-2 score   = {rho_bur_pred:+.3f}")
        if ok.sum():
            print(f"    within-position rho: median {np.nanmedian(pos_rho):+.3f}, "
                  f"{int((pos_rho[ok] < 0).sum())}/{int(ok.sum())} positions NEGATIVE")

        # ---- does a purification tag explain the disagreement? ---------------------
        tag_report = None
        if dom in TAGS:
            a, b, why = TAGS[dom]
            tm = (keep >= a) & (keep <= b)
            rho_no_tag = spearman(pos_pred[~tm], pos_meas[~tm])
            mut_pos = np.array([int(r["positions"]) for r in rows if r["domain"] == dom])
            mut_dd = np.array([float(r["ddg_kcal_mol"]) for r in rows if r["domain"] == dom])
            mut_mm = np.array([float(r["esm2_mm"]) for r in rows if r["domain"] == dom])
            nm = mut_pos > b
            rho_mut_all, rho_mut_no = spearman(mut_mm, mut_dd), spearman(mut_mm[nm], mut_dd[nm])
            print(f"    TAG at residues {a}-{b}: {why}")
            print(f"      measured ΔΔG there {pos_meas[tm].mean():+.2f} kcal/mol "
                  f"(vs {pos_meas[~tm].mean():+.2f} elsewhere) — the tag does not hold the fold up")
            print(f"      ESM-2 score there  {pos_pred[tm].mean():+.2f} "
                  f"(vs {pos_pred[~tm].mean():+.2f} elsewhere)")
            print(f"      per-position rho   {rho_profile:+.3f} -> {rho_no_tag:+.3f} without the tag")
            print(f"      per-mutation rho   {rho_mut_all:+.3f} -> {rho_mut_no:+.3f} without the tag")
            tag_report = {
                "residues": [a, b], "what": why,
                "measured_ddg_in_tag": round(float(pos_meas[tm].mean()), 3),
                "measured_ddg_elsewhere": round(float(pos_meas[~tm].mean()), 3),
                "esm2_in_tag": round(float(pos_pred[tm].mean()), 3),
                "esm2_elsewhere": round(float(pos_pred[~tm].mean()), 3),
                "rho_position_with_tag": round(float(rho_profile), 4),
                "rho_position_without_tag": round(float(rho_no_tag), 4),
                "rho_mutation_with_tag": round(float(rho_mut_all), 4),
                "rho_mutation_without_tag": round(float(rho_mut_no), 4),
            }

        # ---- colour the structure by the per-residue disagreement -------------------
        # Both quantities are z-scored so they live on one scale, then err = predicted - measured.
        # Positive err = ESM-2 is more optimistic than reality at that residue.
        z = lambda v: (v - v.mean()) / (v.std() or 1.0)  # noqa: E731
        err = z(pos_pred) - z(pos_meas)
        by_res = dict(zip(keep.tolist(), err.tolist()))
        write_bfactor_pdb(path, data / f"{dom}_error_bfactor.pdb", by_res, default=0.0)
        write_bfactor_pdb(path, data / f"{dom}_measured_bfactor.pdb",
                          dict(zip(keep.tolist(), pos_meas.tolist())), default=0.0)
        print(f"    wrote data/{dom}_error_bfactor.pdb and data/{dom}_measured_bfactor.pdb "
              "(value in the B-factor column)")

        summary[dom] = {
            "why": DOMAINS[dom], "structure": path.name, "n_positions": len(keep),
            "n_mutations": int(np.sum(pos_n)),
            "rho_position_profile": round(float(rho_profile), 4),
            "rho_burial_vs_measured": round(float(rho_bur_meas), 4),
            "rho_burial_vs_esm2": round(float(rho_bur_pred), 4),
            "median_within_position_rho": (round(float(np.nanmedian(pos_rho)), 4)
                                           if ok.sum() else None),
            "positions_with_negative_rho": int((pos_rho[ok] < 0).sum()) if ok.sum() else 0,
            "positions_scored_for_rho": int(ok.sum()),
            "worst_positions": [int(keep[i]) for i in np.argsort(-np.abs(err))[:5]],
            "plddt_mean": round(plddt.get(dom, float("nan")), 2),
            "ptm": round(ptm.get(dom, float("nan")), 3),
            "purification_tag": tag_report,
        }
        plot_domain(dom, keep, pos_meas, pos_pred, err, pos_bur, xyz, nums, args.run_id, plots)
        write_pml(dom, path.name, keep, err, pymol_dir)

    (data / "position_summary.json").write_text(json.dumps(summary, indent=2))
    print("\nwrote data/position_summary.json")
    plot_summary(summary, matched, per_dom, args.run_id, plots)
    return 0


def plot_domain(dom, pos, meas, pred, err, bur, xyz, nums, run_id, plots: Path) -> None:
    """Per-position profile (position on X, research skill §3) + the 3D trace coloured by error."""
    fig = plt.figure(figsize=(14, 8))
    gs = fig.add_gridspec(2, 2, width_ratios=[1.6, 1], height_ratios=[1, 1])

    z = lambda v: (v - v.mean()) / (v.std() or 1.0)  # noqa: E731
    ax = fig.add_subplot(gs[0, 0])
    ax.plot(pos, z(meas), marker="o", ms=3, lw=1.4, color="#C44E52", label="measured ΔΔG (z)")
    ax.plot(pos, z(pred), marker="s", ms=3, lw=1.4, color="#4C72B0", label="ESM-2 score (z)")
    ax.axhline(0, color="k", lw=0.7)
    ax.set_xlabel("residue position"); ax.set_ylabel("z-score (per domain)")
    ax.set_title(f"{dom} · per-position profile — do the two curves move together?")
    ax.legend(frameon=False, fontsize=8)

    ax = fig.add_subplot(gs[1, 0])
    colors = ["#C44E52" if e > 0 else "#4C72B0" for e in err]
    ax.bar(pos, err, color=colors)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xlabel("residue position")
    ax.set_ylabel("ESM-2 − measured  (z units)")
    ax.set_title("Disagreement per residue · red = ESM-2 too optimistic, blue = too pessimistic")

    ax = fig.add_subplot(gs[0, 1])
    sc = ax.scatter(bur, meas, c=err, cmap="coolwarm", s=26, vmin=-np.abs(err).max(),
                    vmax=np.abs(err).max(), edgecolor="0.3", linewidth=0.3)
    ax.set_xlabel(f"burial (Cα neighbours < {BURIAL_RADIUS:.0f} Å)")
    ax.set_ylabel("mean measured ΔΔG (kcal/mol)")
    ax.set_title("Buried residues should be more fragile")
    plt.colorbar(sc, ax=ax, label="ESM-2 − measured")

    ax = fig.add_subplot(gs[1, 1], projection="3d")
    e = np.full(len(nums), np.nan)
    idx = {n: i for i, n in enumerate(nums)}
    for p, v in zip(pos, err):
        e[idx[p]] = v
    ax.plot(xyz[:, 0], xyz[:, 1], xyz[:, 2], color="0.75", lw=1.2)
    m = ~np.isnan(e)
    p3 = ax.scatter(xyz[m, 0], xyz[m, 1], xyz[m, 2], c=e[m], cmap="coolwarm", s=42,
                    vmin=-np.abs(err).max(), vmax=np.abs(err).max(), depthshade=False)
    ax.set_title(f"{dom} Cα trace coloured by disagreement")
    ax.set_xticklabels([]); ax.set_yticklabels([]); ax.set_zticklabels([])
    plt.colorbar(p3, ax=ax, label="ESM-2 − measured", shrink=0.7)

    fig.suptitle(f"{dom} · {DOMAINS[dom]} · structure from {run_id} (esmfold)", y=1.0)
    fig.tight_layout()
    fig.savefig(plots / f"structure_{dom}.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"    plots/structure_{dom}.png")


def plot_summary(summary, matched, per_dom, run_id, plots: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.6))
    doms = list(summary)
    ax = axes[0]
    x = np.arange(len(doms))
    ax.bar(x - 0.2, [summary[d]["rho_position_profile"] for d in doms], 0.4,
           label="ESM-2 vs measured (per position)", color="#4C72B0")
    ax.bar(x + 0.2, [summary[d]["rho_burial_vs_measured"] for d in doms], 0.4,
           label="burial vs measured", color="#937860")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(x); ax.set_xticklabels(doms)
    ax.set_ylabel("Spearman ρ"); ax.set_title("Per-position agreement, and the burial control")
    ax.legend(frameon=False, fontsize=8)

    ax = axes[1]
    ax.axis("off")
    lines = [f"structures from {run_id} (esmfold)", ""]
    for d in doms:
        s = summary[d]
        lines += [f"{d} — {s['why']}",
                  f"   positions {s['n_positions']}, mutations {s['n_mutations']:,}",
                  f"   pLDDT {s['plddt_mean']:.1f}  pTM {s['ptm']:.2f}"
                  + ("   <- fold NOT reliable" if s["plddt_mean"] < 70 else "   <- confident fold"),
                  f"   per-position ρ      {s['rho_position_profile']:+.3f}",
                  f"   burial vs measured  {s['rho_burial_vs_measured']:+.3f}",
                  f"   burial vs ESM-2     {s['rho_burial_vs_esm2']:+.3f}"]
        t = s.get("purification_tag")
        if t:
            lines += [f"   TAG resi {t['residues'][0]}-{t['residues'][1]}:"
                      f" measured {t['measured_ddg_in_tag']:+.2f} vs ESM-2 {t['esm2_in_tag']:+.2f}",
                      f"   per-mutation ρ  {t['rho_mutation_with_tag']:+.3f}"
                      f" -> {t['rho_mutation_without_tag']:+.3f} without tag"]
        lines += [f"   worst residues      {s['worst_positions']}", ""]
    ax.text(0.0, 1.0, "\n".join(lines), va="top", ha="left", fontsize=9, family="monospace")
    fig.suptitle("06 · Where ESM-2 is wrong on the structure", y=1.03)
    fig.tight_layout()
    fig.savefig(plots / "summary.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("    plots/summary.png")


def write_pml(dom: str, struct_name: str, pos, err, pymol_dir: Path) -> None:
    """A PyMOL script the user can open themselves. Relative paths only; never installed here."""
    worst = [int(pos[i]) for i in np.argsort(-np.abs(err))[:6]]
    pml = f"""# {dom} — ESM-2 vs measured stability, coloured by disagreement.
# Open from THIS folder:   pymol pymol/{dom}.pml
#
# Objects:
#   {dom}_error     : B-factor = (ESM-2 z) - (measured z). Red = ESM-2 too optimistic
#                     (thinks the residue tolerates mutation more than it really does),
#                     blue = too pessimistic, white = agreement.
#   {dom}_measured  : B-factor = mean measured ddG (kcal/mol). Blue = destabilizing.
# Only one structure is loaded per object, so no alignment is needed.

load ../data/{dom}_error_bfactor.pdb, {dom}_error
load ../data/{dom}_measured_bfactor.pdb, {dom}_measured

hide everything
show cartoon, {dom}_error or {dom}_measured
spectrum b, blue_white_red, {dom}_error
spectrum b, blue_white_orange, {dom}_measured

# the residues where ESM-2 disagrees most with the measurement
select worst, {dom}_error and resi {"+".join(str(w) for w in worst)}
show sticks, worst and not (name C+N+O)
label worst and name CA, "%s%s" % (resn, resi)
color green, worst and name CA

bg_color white
set cartoon_transparency, 0.1
orient {dom}_error
group {dom}, {dom}_error {dom}_measured

# What to look at:
#  1. Are the red (over-optimistic) residues buried or on the surface?
#  2. Do {dom}_error and {dom}_measured disagree in the same places, or everywhere?
#  3. The labelled green residues are the six worst disagreements: {worst}
"""
    (pymol_dir / f"{dom}.pml").write_text(pml)
    print(f"    pymol/{dom}.pml")


if __name__ == "__main__":
    raise SystemExit(main())
