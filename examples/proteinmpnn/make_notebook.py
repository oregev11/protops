"""Write the ProteinMPNN example's notebook, designs_msa.ipynb: the designs side by side, and how alike they are.

Run it from the repo root once designs.csv exists (step 3 of examples/proteinmpnn/README.md):
    python3 -I examples/proteinmpnn/make_notebook.py [--data data/proteinmpnn] [--out data/proteinmpnn/designs_msa.ipynb]
    pipenv run jupyter lab data/proteinmpnn/designs_msa.ipynb
The notebook reads `designs.csv` (and any `designs_t<T>.csv`) from `--data` and needs `pandas`, `matplotlib` and `jupyterlab`
(`pipenv run pip install pandas matplotlib jupyterlab`, once).
"""

import argparse
import json
from pathlib import Path

CELLS = [
    ("markdown", """\
# ProteinMPNN designs for crambin: the alignment and how alike they are

ProteinMPNN was given the backbone of crambin (1CRN, 46 residues) and asked for new sequences that fit it, with residues
1-10 kept as they are and no cysteine elsewhere. This page puts the designs **side by side** (a multiple sequence alignment),
shows **which positions the designs agree on**, and **how similar they are to each other and to crambin**.
Run the cells top to bottom; edit and re-run anything."""),
    ("code", """\
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

DATA = "data/proteinmpnn"
NATIVE = "TTCCPSIVARSNFNVCRLPGTPEALCATYTGCIIIPGATCPGDYAN"   # crambin, chain A of 1CRN
FIXED = range(1, 11)                                        # the residues we asked ProteinMPNN to keep (fixed_positions=1-10)

designs = pd.read_csv(f"{DATA}/designs.csv").sort_values("proteinmpnn_ll", ascending=False, ignore_index=True)
names = ["crambin"] + [f"design {i + 1}" for i in range(len(designs))]
seqs = [NATIVE] + list(designs.sequence)
print(f"{len(designs)} designs, {len(NATIVE)} residues each; design 1 has the best proteinmpnn_ll")"""),
    ("markdown", """\
## 1 · The alignment

All designs are written for one backbone, so every sequence has the same length and **no gaps**: column *n* is residue *n* in
every row, and aligning them needs no alignment program. Colours are amino-acid classes; **a faded letter is the same as
crambin's**, so what ProteinMPNN changed stands out. The bracket marks the residues we kept fixed."""),
    ("code", """\
CLASSES = {"hydrophobic": ("AVILMFWY", "#f4a261"), "polar": ("STNQH", "#8ecae6"), "positive": ("KR", "#4361ee"),
           "negative": ("DE", "#e63946"), "special": ("GP", "#2a9d8f"), "cysteine": ("C", "#ffd60a")}
COLOR = {aa: color for letters, color in CLASSES.values() for aa in letters}

fig, ax = plt.subplots(figsize=(15, 0.42 * len(seqs) + 1.2))
for row, seq in enumerate(seqs):
    for col, aa in enumerate(seq):
        same = row > 0 and aa == NATIVE[col]
        ax.add_patch(plt.Rectangle((col, row), 1, 1, color=COLOR[aa], alpha=0.35 if same else 1))
        ax.text(col + 0.5, row + 0.5, aa, ha="center", va="center", fontsize=9, fontweight="normal" if same else "bold")
ax.set_xlim(0, len(NATIVE)); ax.set_ylim(len(seqs), 0)
ax.set_yticks([i + 0.5 for i in range(len(seqs))], names)
ax.set_xticks([i + 0.5 for i in range(4, len(NATIVE), 5)], [str(i + 1) for i in range(4, len(NATIVE), 5)])
ax.annotate("", xy=(FIXED[0] - 1, -0.15), xytext=(FIXED[-1], -0.15), arrowprops=dict(arrowstyle="-", lw=2), annotation_clip=False)
ax.text((FIXED[0] - 1 + FIXED[-1]) / 2, -0.3, "kept fixed", ha="center", va="bottom", fontsize=9)
ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=c, label=k) for k, (_, c) in CLASSES.items()],
          ncol=len(CLASSES), loc="upper center", bbox_to_anchor=(0.5, -0.06), frameon=False)
ax.set_title("Crambin (top) and the designs, best proteinmpnn_ll first")
plt.show()"""),
    ("markdown", """\
## 2 · Which positions do the designs agree on?

For each position: the share of designs that carry the **same letter as crambin**. 100% = never changed. The grey band is the
fixed part, which must be 100%. Low bars are where the backbone allows many answers."""),
    ("code", """\
kept = np.array([[seq[i] == NATIVE[i] for i in range(len(NATIVE))] for seq in seqs[1:]]).mean(axis=0)
fig, ax = plt.subplots(figsize=(15, 3))
ax.axvspan(FIXED[0] - 1.5, FIXED[-1] - 0.5, color="lightgray", alpha=0.6, label="fixed")
ax.bar(range(1, len(NATIVE) + 1), kept * 100, color="tab:blue")
ax.set_xlabel("residue number"); ax.set_ylabel("% designs equal to crambin"); ax.set_ylim(0, 105); ax.legend(loc="lower right")
plt.show()
print("positions every design changed:", [i + 1 for i in np.where(kept == 0)[0]])"""),
    ("markdown", """\
## 3 · How similar are the sequences?

**Identity** = the share of positions with the same letter. Left: every sequence against every other (crambin first).
Right: each design against crambin; about half is normal for ProteinMPNN at this temperature, and far below 30% would point
at a wrong chain or numbering."""),
    ("code", """\
identity = np.array([[np.mean([x == y for x, y in zip(a, b)]) for b in seqs] for a in seqs])
fig, (left, right) = plt.subplots(1, 2, figsize=(15, 5.5), gridspec_kw={"width_ratios": [1.2, 1]})
image = left.imshow(identity * 100, cmap="Blues", vmin=0, vmax=100)
left.set_xticks(range(len(names)), names, rotation=60, ha="right"); left.set_yticks(range(len(names)), names)
for i in range(len(names)):
    for j in range(len(names)):
        left.text(j, i, f"{identity[i, j] * 100:.0f}", ha="center", va="center", fontsize=8, color="white" if identity[i, j] > 0.6 else "black")
fig.colorbar(image, ax=left, label="% identity", shrink=0.8)
left.set_title("Identity between all pairs")
right.barh(names[1:], identity[0, 1:] * 100, color="tab:blue"); right.invert_yaxis(); right.set_xlim(0, 100)
right.set_xlabel("% identical to crambin"); right.set_title("Each design against crambin")
plt.show()"""),
    ("markdown", "## 4 · Did ProteinMPNN follow the recipe?\n\nThe three things we asked for, checked on the table below."),
    ("code", """\
free = [i for i in range(len(NATIVE)) if i + 1 not in FIXED]
summary = pd.DataFrame({
    "design": names[1:],
    "proteinmpnn_ll": designs.proteinmpnn_ll.round(3),
    "% identical to crambin": (identity[0, 1:] * 100).round(0),
    "fixed part kept": [all(s[i - 1] == NATIVE[i - 1] for i in FIXED) for s in seqs[1:]],
    "cysteines in the redesigned part": [sum(s[i] == "C" for i in free) for s in seqs[1:]],
})
print(f"fixed part kept in {summary['fixed part kept'].sum()}/{len(summary)} designs; "
      f"cysteines in the redesigned part: {summary['cysteines in the redesigned part'].sum()} (must be 0)")
summary"""),
    ("markdown", """\
## 5 · Turn up the temperature

**Temperature** is how adventurous ProteinMPNN is when it picks each residue: near 0 it nearly always takes its favourite, higher
it samples more freely. The same recipe was run at several temperatures (step 5 of the README; files `designs_t<T>.csv`, and the
run above is T = 0.1). Higher temperature should give sequences that are **less like crambin**, **less like each other**
(more diverse) and that **fit the backbone worse** (a lower `proteinmpnn_ll`)."""),
    ("code", """\
import glob
import re

runs = {0.1: designs}
for path in glob.glob(f"{DATA}/designs_t*.csv"):
    runs[float(re.search(r"designs_t([\\d.]+)\\.csv", path).group(1))] = pd.read_csv(path)

def identity_of(a, b):
    return np.mean([x == y for x, y in zip(a, b)])

temperatures = sorted(runs)
to_crambin = {t: [identity_of(NATIVE, s) * 100 for s in runs[t].sequence] for t in temperatures}
between = {t: np.mean([identity_of(x, y) * 100 for i, x in enumerate(runs[t].sequence) for y in runs[t].sequence[i + 1:]]) for t in temperatures}
by_temperature = pd.DataFrame({"% identical to crambin": [np.mean(to_crambin[t]) for t in temperatures],
                               "% identical between designs": [between[t] for t in temperatures],
                               "mean proteinmpnn_ll": [runs[t].proteinmpnn_ll.mean() for t in temperatures]},
                              index=pd.Index(temperatures, name="temperature")).round(2)
by_temperature"""),
    ("code", """\
fig, (a, b, c) = plt.subplots(1, 3, figsize=(15, 4))
for t in temperatures:
    a.scatter([t] * len(to_crambin[t]), to_crambin[t], color="tab:blue", alpha=0.4)
a.plot(temperatures, by_temperature["% identical to crambin"], color="black", marker="o", label="mean"); a.legend()
a.set_ylabel("% identical to crambin"); a.set_title("Designs drift away from crambin")
b.plot(temperatures, by_temperature["% identical between designs"], color="tab:green", marker="o")
b.set_ylabel("% identical between designs"); b.set_title("...and from each other (more diverse)")
c.plot(temperatures, by_temperature["mean proteinmpnn_ll"], color="tab:red", marker="o")
c.set_ylabel("mean proteinmpnn_ll (higher = better fit)"); c.set_title("...and fit the backbone worse")
for axis in (a, b, c):
    axis.set_xlabel("temperature")
plt.tight_layout(); plt.show()"""),
    ("markdown", """\
`proteinmpnn_ll` is the mean log-likelihood per redesigned residue: **higher = a better fit to the backbone**. It says how
well a sequence fits this backbone, **not** that the protein is stable or will fold. To score crambin's own sequence for
comparison, run `protops run submit --model proteinmpnn --task score …` (see models/proteinmpnn/README.md)."""),
]


def notebook() -> dict:
    """The notebook as nbformat 4 JSON."""
    cells = [{"cell_type": kind, "metadata": {}, "source": text.splitlines(keepends=True),
              **({"outputs": [], "execution_count": None} if kind == "code" else {})} for kind, text in CELLS]
    return {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
            "nbformat": 4, "nbformat_minor": 5}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default="data/proteinmpnn", help="the folder holding designs.csv")
    parser.add_argument("--out", help="the notebook to write (default: designs_msa.ipynb in --data)")
    args = parser.parse_args(argv)
    out = Path(args.out or Path(args.data) / "designs_msa.ipynb")
    code = notebook()
    for cell in code["cells"]:   # Jupyter runs a notebook from its own folder: point it at --data by absolute path
        cell["source"] = [line.replace('DATA = "data/proteinmpnn"', f'DATA = "{Path(args.data).resolve()}"') for line in cell["source"]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(code, indent=1))
    print(f"wrote {out}\nopen it:  pipenv run jupyter lab {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
