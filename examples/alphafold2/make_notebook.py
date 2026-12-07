"""Write the AlphaFold2 example's notebook, folds_analysis.ipynb: how good are the folds, against the crystal structure.

Run it from the repo root once the folds exist (step 4 of examples/alphafold2/README.md):
    python3 -I examples/alphafold2/make_notebook.py [--data data/alphafold2] [--ref examples/alphafold2/1ubq.pdb] [--out FILE]
    pipenv run jupyter lab data/alphafold2/folds_analysis.ipynb
It reads `fold_r<recycles>.csv` (scores) and `fold_r<recycles>.pdb` (structure) from `--data`; needs `pandas`, `matplotlib`,
`numpy` and `jupyterlab`.
"""

import argparse
import json
from pathlib import Path

CELLS = [
    ("markdown", """\
# AlphaFold2 folds of ubiquitin: how good are they?

AlphaFold2 was given only the **sequence** of ubiquitin (76 residues; single-sequence mode, so no alignment search) and folded
it three times, with 1, 3 and 6 **recycles** (the network refines its own answer that many times). We know the real
structure (crystal 1UBQ), so we can check each fold against it. This page shows **how sure AlphaFold2 says it is** (pLDDT, pTM),
**how far the fold is from the crystal** (C-alpha RMSD), **where in the chain it is unsure**, and **what more recycles buy**.
Run the cells top to bottom; edit and re-run anything."""),
    ("code", """\
import glob
import re

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

DATA = "data/alphafold2"
REF = "examples/alphafold2/1ubq.pdb"      # the crystal structure, shipped with the repo


def read_ca(path):
    \"\"\"The C-alpha atoms of the first chain of a PDB file: coordinates (n, 3) and the B-factor column (AlphaFold2 writes pLDDT there).\"\"\"
    atoms = [line for line in open(path) if line.startswith("ATOM") and line[12:16].strip() == "CA"]
    chain = atoms[0][21]
    atoms = [line for line in atoms if line[21] == chain]
    return np.array([[float(line[30:38]), float(line[38:46]), float(line[46:54])] for line in atoms]), np.array([float(line[60:66]) for line in atoms])


def rmsd(a, b):
    \"\"\"C-alpha RMSD in angstrom after the best rigid superposition (Kabsch); also returns `a` moved onto `b`.\"\"\"
    a0, b0 = a - a.mean(0), b - b.mean(0)
    u, s, vt = np.linalg.svd(a0.T @ b0)
    rotation = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    moved = a0 @ rotation + b.mean(0)
    return float(np.sqrt(((moved - b) ** 2).sum(1).mean())), moved


crystal, _ = read_ca(REF)
folds = {}
for path in glob.glob(f"{DATA}/fold_r*.pdb"):
    recycles = int(re.search(r"fold_r(\\d+)\\.pdb", path).group(1))
    xyz, plddt = read_ca(path)
    assert len(xyz) == len(crystal), f"{path}: {len(xyz)} residues, the crystal has {len(crystal)}"
    scores = pd.read_csv(f"{DATA}/fold_r{recycles}.csv").iloc[0]
    folds[recycles] = dict(xyz=xyz, plddt=plddt, rmsd=rmsd(xyz, crystal)[0],
                           plddt_mean=scores["alphafold2_plddt_mean"], ptm=scores["alphafold2_ptm"])
recycles_list = sorted(folds)
print(f"{len(folds)} folds of {len(crystal)} residues, recycles {recycles_list}")"""),
    ("markdown", """\
## 1 · The scores, and the real error

**pLDDT** (0-100) is AlphaFold2's confidence per residue; `alphafold2_plddt_mean` is its average (above 90 very high, 70-90
confident, below 50 do not trust). **pTM** (0-1) is its confidence in the whole fold. **RMSD** is the real error against the
crystal: the average distance between matching C-alpha atoms after superposing the two (below 1 A is nearly the same
structure, above 5 A is a different fold). A model can be sure and wrong: this table puts the two side by side."""),
    ("code", """\
table = pd.DataFrame({"recycles": recycles_list,
                      "mean pLDDT": [folds[r]["plddt_mean"] for r in recycles_list],
                      "pTM": [folds[r]["ptm"] for r in recycles_list],
                      "C-alpha RMSD to crystal (A)": [folds[r]["rmsd"] for r in recycles_list]}).round(2).set_index("recycles")
table"""),
    ("markdown", """\
## 2 · Where is AlphaFold2 unsure?

pLDDT for every residue, read from the B-factor column of each fold's PDB. Dips are loops and ends, which are floppy in the real
protein too. The real error at each residue (distance to the crystal, right) should be large where pLDDT is low."""),
    ("code", """\
best = max(folds, key=lambda r: folds[r]["plddt_mean"])
_, moved = rmsd(folds[best]["xyz"], crystal)
fig, (left, right) = plt.subplots(1, 2, figsize=(15, 4), sharex=True)
for r in recycles_list:
    left.plot(range(1, len(crystal) + 1), folds[r]["plddt"], label=f"{r} recycles")
for lo, hi, color in [(0, 50, "#ffcdd2"), (50, 70, "#ffe0b2"), (70, 90, "#fff9c4"), (90, 100, "#c8e6c9")]:
    left.axhspan(lo, hi, color=color, alpha=0.5, zorder=0)
left.set_ylim(0, 100); left.set_xlabel("residue number"); left.set_ylabel("pLDDT"); left.legend(loc="lower left")
left.set_title("AlphaFold2's confidence per residue")
right.bar(range(1, len(crystal) + 1), np.linalg.norm(moved - crystal, axis=1), color="tab:red")
right.set_xlabel("residue number"); right.set_ylabel("distance to the crystal (A)")
right.set_title(f"The real error per residue ({best} recycles)")
plt.show()"""),
    ("markdown", """\
## 3 · The fold on top of the crystal

The C-alpha trace of the fold (best pLDDT) superposed on the crystal structure, seen from two sides. Where the two lines
separate is where AlphaFold2 is wrong."""),
    ("code", """\
fig, axes = plt.subplots(1, 2, figsize=(12, 5.5), subplot_kw={"projection": "3d"})
for ax, (elev, azim) in zip(axes, [(20, 30), (80, 0)]):
    for xyz, color, label in [(crystal, "black", "crystal 1UBQ"), (moved, "tab:orange", f"AlphaFold2 ({best} recycles)")]:
        ax.plot(*xyz.T, color=color, lw=2, label=label)
    ax.view_init(elev, azim); ax.set_axis_off()
axes[0].legend(loc="upper left")
plt.show()"""),
    ("markdown", """\
## 4 · What do more recycles buy?

Each recycle feeds the prediction back into the network. Usually the confidence rises and the error falls for the first few, then
flattens; on a small protein like ubiquitin, 1 recycle may already be close. Sumida et al. used 10 and 6 for their designs."""),
    ("code", """\
fig, (a, b, c) = plt.subplots(1, 3, figsize=(15, 3.8))
a.plot(recycles_list, [folds[r]["plddt_mean"] for r in recycles_list], marker="o", color="tab:blue"); a.set_ylabel("mean pLDDT")
b.plot(recycles_list, [folds[r]["ptm"] for r in recycles_list], marker="o", color="tab:green"); b.set_ylabel("pTM")
c.plot(recycles_list, [folds[r]["rmsd"] for r in recycles_list], marker="o", color="tab:red"); c.set_ylabel("RMSD to crystal (A)")
for axis in (a, b, c):
    axis.set_xlabel("recycles"); axis.set_xticks(recycles_list)
plt.tight_layout(); plt.show()"""),
    ("markdown", """\
A fold with a high pLDDT and a low RMSD is one you can believe. **Read pLDDT before trusting a fold**: for a *new* sequence
(a design) there is no crystal to compare with, and pLDDT is all you have. Single-sequence AlphaFold2 can fail on small proteins
that need an alignment (the wrapper's README shows crambin at pLDDT 39, which the low score honestly reported)."""),
]


def notebook(cells=CELLS) -> dict:
    """The notebook as nbformat 4 JSON."""
    out = [{"cell_type": kind, "metadata": {}, "source": text.splitlines(keepends=True),
            **({"outputs": [], "execution_count": None} if kind == "code" else {})} for kind, text in cells]
    return {"cells": out, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
            "nbformat": 4, "nbformat_minor": 5}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default="data/alphafold2", help="the folder holding fold_r<N>.csv and fold_r<N>.pdb")
    parser.add_argument("--ref", default="examples/alphafold2/1ubq.pdb", help="the crystal structure to compare with")
    parser.add_argument("--out", help="the notebook to write (default: folds_analysis.ipynb in --data)")
    args = parser.parse_args(argv)
    out = Path(args.out or Path(args.data) / "folds_analysis.ipynb")
    code = notebook()
    for cell in code["cells"]:   # Jupyter runs a notebook from its own folder: point it at the files by absolute path
        cell["source"] = [line.replace('DATA = "data/alphafold2"', f'DATA = "{Path(args.data).resolve()}"')
                          .replace('REF = "examples/alphafold2/1ubq.pdb"', f'REF = "{Path(args.ref).resolve()}"')
                          for line in cell["source"]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(code, indent=1))
    print(f"wrote {out}\nopen it:  pipenv run jupyter lab {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
