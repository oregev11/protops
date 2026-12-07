"""Write the rosetta_relax example's notebook, relax_analysis.ipynb: the original ubiquitin against its relaxed copy.

Run it from the repo root once the relax has finished (README steps 2 and 3):
    python3 -I examples/rosetta_relax/make_notebook.py [--data data/rosetta_relax] [--ref examples/alphafold2/1ubq.pdb] [--out FILE]
    pipenv run jupyter lab data/rosetta_relax/relax_analysis.ipynb
It reads `scores.csv`, `relaxed.pdb` and `original_score.json` from `--data`; needs `pandas`, `matplotlib`, `numpy` and `jupyterlab`.
"""

import argparse
import json
from pathlib import Path

CELLS = [
    ("markdown", """\
# Ubiquitin, before and after Rosetta FastRelax

The crystal structure of ubiquitin (1UBQ, 76 residues) went into **FastRelax**, which repeatedly repacks the sidechains and
minimizes the energy of sidechains and backbone while ramping up the repulsion between atoms. It came out with hydrogens added,
sidechains in better places and a lower **Rosetta energy** (REU, lower is better). The backbone was held near the start
(`constrain_to_start`), so the fold is the same: this page measures **how much it moved, where, and what the energy gained**.
Run the cells top to bottom; edit and re-run anything."""),
    ("code", """\
import json
import re

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

DATA = "data/rosetta_relax"
REF = "examples/alphafold2/1ubq.pdb"      # the original: the crystal structure, shipped with the repo


def read_atoms(path):
    \"\"\"Heavy atoms of the first chain as {(residue number + insertion code, atom name): xyz}, residue names, in residue order.
    Hydrogens (Rosetta adds them, the crystal has none) are dropped by the element column; waters and ligands by HETATM.\"\"\"
    atoms, names, chain = {}, {}, None
    for line in open(path):
        if not line.startswith("ATOM") or line[16] not in " A":
            continue
        chain = chain or line[21]
        element = line[76:78].strip() or re.sub(r"[^A-Z]", "", line[12:16].strip().upper())[:1]
        if line[21] != chain or element == "H":
            continue
        residue = line[22:27].strip()
        atoms[residue, line[12:16].strip()] = np.array([float(line[30:38]), float(line[38:46]), float(line[46:54])])
        names[residue] = line[17:20]
    return atoms, names


def kabsch(a, b):
    \"\"\"`a` moved onto `b` by the best rigid superposition (rows are matching points).\"\"\"
    a0, b0 = a - a.mean(0), b - b.mean(0)
    u, s, vt = np.linalg.svd(a0.T @ b0)
    rotation = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    return a0 @ rotation + b.mean(0)


def rmsd(a, b):
    \"\"\"RMSD in angstrom after the best rigid superposition.\"\"\"
    return float(np.sqrt(((kabsch(a, b) - b) ** 2).sum(1).mean()))


def dihedral(p0, p1, p2, p3):
    \"\"\"The torsion angle in degrees defined by four points.\"\"\"
    b0, b1, b2 = p0 - p1, p2 - p1, p3 - p2
    b1 = b1 / np.linalg.norm(b1)
    v, w = b0 - (b0 @ b1) * b1, b2 - (b2 @ b1) * b1
    return float(np.degrees(np.arctan2(np.cross(b1, v) @ w, v @ w)))


def phi_psi(atoms, residues):
    \"\"\"(phi, psi) per residue in degrees; NaN where a neighbour is missing (the chain ends).\"\"\"
    out = []
    for i, r in enumerate(residues):
        phi = psi = np.nan
        if i > 0:
            phi = dihedral(atoms[residues[i - 1], "C"], atoms[r, "N"], atoms[r, "CA"], atoms[r, "C"])
        if i < len(residues) - 1:
            psi = dihedral(atoms[r, "N"], atoms[r, "CA"], atoms[r, "C"], atoms[residues[i + 1], "N"])
        out.append((phi, psi))
    return np.array(out)


original, names = read_atoms(REF)
relaxed, _ = read_atoms(f"{DATA}/relaxed.pdb")
residues = list(dict.fromkeys(r for r, _ in original))            # residue order of the crystal
assert all((r, "CA") in relaxed for r in residues), "the relaxed PDB lacks residues of the original"
shared = [key for key in original if key in relaxed]               # heavy atoms present in both (the relaxed copy may add OXT)
ca_before = np.array([original[r, "CA"] for r in residues])
ca_after = np.array([relaxed[r, "CA"] for r in residues])
model = pd.read_csv(f"{DATA}/scores.csv").iloc[0]
before = json.load(open(f"{DATA}/original_score.json"))
print(f"{len(residues)} residues, {len(shared)} heavy atoms in both structures")"""),
    ("markdown", """\
## 1 · The numbers

**Energy** is Rosetta's `ref2015` score of the structure, before (the crystal, scored without relaxing, the same way) and after.
Crystals have small clashes and strained sidechains by Rosetta's measure, so relaxing lowers the energy a lot even when nothing
important moves. **RMSD** is the average distance between matching atoms after superposing the two structures: **C-alpha**
looks at the backbone only, **all heavy atoms** adds the sidechains. The last row is the model's own number for the C-alpha
RMSD: it should match ours."""),
    ("code", """\
ca_rmsd = rmsd(ca_after, ca_before)
heavy_rmsd = rmsd(np.array([relaxed[k] for k in shared]), np.array([original[k] for k in shared]))
table = pd.Series({
    "energy before (REU)": before["total_score"],
    "energy after (REU)": model["rosetta_relax_total_score"],
    "energy gained (REU)": model["rosetta_relax_total_score"] - before["total_score"],
    "C-alpha RMSD (A)": ca_rmsd,
    "all heavy atoms RMSD (A)": heavy_rmsd,
    "C-alpha RMSD reported by the model (A)": model["rosetta_relax_rmsd_to_input"],
}, name="ubiquitin").round(2).to_frame()
table"""),
    ("markdown", """\
## 2 · Where did it move?

The distance each residue's C-alpha moved (left) and the distance each residue's sidechain tip moved (right: the farthest
sidechain atom, since sidechains are what relax mostly rearranges). The backbone moves a little everywhere and most at the
last residues, the floppy C-terminal tail; sidechain tips move further, those of surface residues most."""),
    ("code", """\
moved = kabsch(ca_after, ca_before)
backbone_shift = np.linalg.norm(moved - ca_before, axis=1)
after_on_before = kabsch(np.array([relaxed[k] for k in shared]), np.array([original[k] for k in shared]))
BACKBONE = ("N", "CA", "C", "O", "OXT")                              # everything else is a sidechain atom
shift = dict(zip(shared, np.linalg.norm(after_on_before - np.array([original[k] for k in shared]), axis=1)))
tip_shift = [max(d for (res, name), d in shift.items() if res == r and name not in BACKBONE) if any(
    res == r and name not in BACKBONE for res, name in shift) else 0 for r in residues]
x = range(1, len(residues) + 1)
fig, (left, right) = plt.subplots(1, 2, figsize=(15, 3.8), sharex=True)
left.bar(x, backbone_shift, color="tab:blue"); left.set_title("Backbone: C-alpha shift per residue")
right.bar(x, tip_shift, color="tab:orange"); right.set_title("Sidechains: farthest atom shift per residue")
for axis in (left, right):
    axis.set_xlabel("residue number"); axis.set_ylabel("distance moved (A)")
plt.show()
print(f"most moved sidechains: " + ", ".join(f"{names[residues[i]]}{i + 1} ({tip_shift[i]:.1f} A)" for i in np.argsort(tip_shift)[::-1][:5]))"""),
    ("markdown", """\
## 3 · Did the backbone angles change?

Each residue's backbone is described by two torsion angles, **phi** and **psi**; plotting them gives the **Ramachandran map**.
Helix residues cluster at the left-middle, strand residues at the top-left. Each arrow goes from the original angles to the
relaxed ones: short arrows mean the secondary structure was kept (the restraint to the start did its job)."""),
    ("code", """\
angles_before, angles_after = phi_psi(original, residues), phi_psi(relaxed, residues)
turn = (angles_after - angles_before + 180) % 360 - 180            # the shortest way around the circle
fig, ax = plt.subplots(figsize=(5.5, 5.5))
ax.scatter(*angles_before.T, s=14, color="black", label="original")
ax.quiver(*angles_before.T, *turn.T, angles="xy", scale_units="xy", scale=1, width=0.003, color="tab:red")
ax.scatter(*(angles_before + turn).T, s=14, color="tab:red", label="relaxed")
ax.set_xlim(-180, 180); ax.set_ylim(-180, 180); ax.axhline(0, lw=0.5, color="grey"); ax.axvline(0, lw=0.5, color="grey")
ax.set_xlabel("phi (degrees)"); ax.set_ylabel("psi (degrees)"); ax.legend(loc="upper right"); ax.set_title("Ramachandran map")
plt.show()
print(f"median angle change {np.nanmedian(np.abs(turn)):.1f} degrees, largest {np.nanmax(np.abs(turn)):.0f} degrees")"""),
    ("markdown", """\
## 4 · The two backbones on top of each other

The C-alpha trace of the original (black) and the relaxed copy (red), superposed, seen from two sides. They should be hard to tell apart."""),
    ("code", """\
fig, axes = plt.subplots(1, 2, figsize=(12, 5.5), subplot_kw={"projection": "3d"})
for ax, (elev, azim) in zip(axes, [(20, 30), (80, 0)]):
    for xyz, color, label in [(ca_before, "black", "original (1UBQ)"), (moved, "tab:red", "relaxed")]:
        ax.plot(*xyz.T, color=color, lw=2, label=label)
    ax.view_init(elev, azim); ax.set_axis_off()
axes[0].legend(loc="upper left")
plt.show()"""),
    ("markdown", """\
## What to take away

FastRelax kept the fold (a C-alpha RMSD well under 1.5 A except at the loose tail, backbone angles shifted by a few degrees) and
bought a large drop in Rosetta energy, with the sidechains rearranging more than the backbone. **The energy only means something against the same protein scored the same way**: compare
this relaxed copy with this original, or two designs relaxed with the same parameters, never numbers across proteins.
Try `--param constrain_to_start=false` (free relax) to see the backbone drift further for a lower energy."""),
]


def notebook(cells=CELLS) -> dict:
    """The notebook as nbformat 4 JSON."""
    out = [{"cell_type": kind, "metadata": {}, "source": text.splitlines(keepends=True),
            **({"outputs": [], "execution_count": None} if kind == "code" else {})} for kind, text in cells]
    return {"cells": out, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
            "nbformat": 4, "nbformat_minor": 5}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default="data/rosetta_relax", help="the folder holding scores.csv, relaxed.pdb, original_score.json")
    parser.add_argument("--ref", default="examples/alphafold2/1ubq.pdb", help="the original structure that was relaxed")
    parser.add_argument("--out", help="the notebook to write (default: relax_analysis.ipynb in --data)")
    args = parser.parse_args(argv)
    out = Path(args.out or Path(args.data) / "relax_analysis.ipynb")
    code = notebook()
    for cell in code["cells"]:   # Jupyter runs a notebook from its own folder: point it at the files by absolute path
        cell["source"] = [line.replace('DATA = "data/rosetta_relax"', f'DATA = "{Path(args.data).resolve()}"')
                          .replace('REF = "examples/alphafold2/1ubq.pdb"', f'REF = "{Path(args.ref).resolve()}"')
                          for line in cell["source"]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(code, indent=1))
    print(f"wrote {out}\nopen it:  pipenv run jupyter lab {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
