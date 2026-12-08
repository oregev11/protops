"""Write the PETase example's one notebook, eda_and_analysis.ipynb: all the steps after scoring.

Run it from the repo root once scores.csv exists (step 8 of research/petase/README.md):
    python3 -I research/petase/make_notebook.py [--data data/petase] [--out data/petase/eda_and_analysis.ipynb]
    pipenv run jupyter lab data/petase/eda_and_analysis.ipynb
The notebook reads only `scores.csv` from `--data` and needs `pandas`, `matplotlib` and `jupyterlab`
(the guide shows how to install them). It holds the exploration, the ranking, and how to read the result.
"""

import argparse
import json

REGION = [117, 119, 121, 140, 159, 165, 168, 180, 186, 188, 214, 224, 233, 280]  # the 14 positions of step 5

CELLS = [
    ("markdown", """\
# PETase: exploration and analysis

Each design is one ESM-IF sample of the 14 free positions. `esm2_ll` is how natural ESM-2 finds the whole sequence,
`esm_if_ll` how well ESM-IF thinks it fits the backbone (both: higher = better; **neither is a stability measure**).
The coloured marks are the controls from the papers. Run the cells top to bottom; edit and re-run anything."""),
    ("code", f"""\
import re

import matplotlib.pyplot as plt
import pandas as pd

DATA = "data/petase"
REGION = {REGION}
FIRST = 30  # 5XJH numbers chain A from 30; the papers use the same numbers
KNOWN = ["S121E", "D186H", "R280A", "R224Q", "N233K", "L117F", "Q119Y", "T140D", "W159H", "G165A", "I168R",
         "A180I", "S188Q", "S214H", "N246D"]  # the substitutions the papers made
COLORS = {{"wild type": "black", "stabilized": "tab:green", "less-stable variant": "tab:orange",
          "destabilizing single": "tab:red"}}"""),
    ("markdown", "## Load\n\nOne row per unique sequence (`scores.csv`, written by `scores_csv.py`); substitutions use the structure's numbers."),
    ("code", """\
scores = pd.read_csv(f"{DATA}/scores.csv", keep_default_na=False, na_values=[""])
scores["subs"] = scores.substitutions.fillna("").str.split()
designs = scores[scores.group == "design"]
controls = scores[scores.group != "design"].rename(columns={"name": "control"})
wild_type = scores.loc[scores["name"] == "wild_type", "sequence"].iloc[0]
wt = controls[controls.control == "wild_type"].iloc[0]
print(f"{len(designs)} unique designs, {len(controls)} controls")
scores.describe()"""),
    ("markdown", "## 1 · Ranking\n\nThe controls against the designs: `designs below` is the share of unique designs scoring lower than the control."),
    ("code", """\
table = controls[["control", "group", "esm2_ll", "esm_if_ll"]].copy()
table["Δ esm2 vs wild type"] = table.esm2_ll - wt.esm2_ll
table["designs below (esm2)"] = [(designs.esm2_ll < v).mean() for v in table.esm2_ll]
table.sort_values("esm2_ll", ascending=False).style.format(
    {"esm2_ll": "{:.3f}", "esm_if_ll": "{:.3f}", "Δ esm2 vs wild type": "{:+.4f}", "designs below (esm2)": "{:.0%}"})"""),
    ("code", """\
designs.nlargest(10, "esm2_ll")[["esm2_ll", "esm_if_ll", "n_subs", "substitutions"]]"""),
    ("markdown", "## 2 · Where do the controls fall among the designs?\n\n"
                 "If a score cannot put the red lines (destabilizing) left of the green ones (stabilized), it is not telling you about stability."),
    ("code", """\
ax = designs.esm2_ll.plot.hist(bins=30, color="lightgray", figsize=(9, 4))
top = ax.get_ylim()[1]
for kind, rows in controls.groupby("group"):
    ax.vlines(rows.esm2_ll, 0, top, color=COLORS[kind], alpha=0.8, label=kind)
ax.set_xlabel("esm2_ll (higher = more natural)")
ax.set_ylabel("designs")
ax.legend()
plt.show()"""),
    ("markdown", "## 3 · Every control against the wild type"),
    ("code", """\
ordered = controls.sort_values("esm2_ll")
plt.figure(figsize=(8, 0.3 * len(ordered) + 1))
plt.barh(ordered.control, ordered.esm2_ll - wt.esm2_ll, color=ordered.group.map(COLORS))
plt.axvline(0, color="black", linewidth=0.8)
plt.xlabel("esm2_ll minus the wild type's")
plt.tight_layout()
plt.show()"""),
    ("markdown", "## 4 · Do more substitutions mean a lower score?"),
    ("code", """\
designs.plot.scatter("n_subs", "esm2_ll", alpha=0.5, figsize=(7, 4))
plt.xlabel("substitutions vs the wild type")
plt.show()"""),
    ("markdown", "## 5 · What did ESM-IF put at each free position?\n\n"
                 "Columns are the 14 free positions (wild-type residue first); darker = more designs chose that amino acid."),
    ("code", """\
freq = pd.DataFrame({pos: pd.Series([s[pos - FIRST] for s in designs.sequence]).value_counts(normalize=True)
                     for pos in REGION}).fillna(0)
plt.figure(figsize=(9, 6))
plt.imshow(freq, aspect="auto", cmap="Blues")
plt.xticks(range(len(REGION)), [f"{wild_type[pos - FIRST]}{pos}" for pos in REGION], rotation=60)
plt.yticks(range(len(freq)), freq.index)
plt.colorbar(label="share of designs")
plt.show()"""),
    ("markdown", "## 6 · Do the designs rediscover the papers' substitutions?\n\n"
                 "Circular by construction (the region came from these papers), so read it as \"does ESM-IF like the authors' choice\"."),
    ("code", """\
carried = designs.subs.explode().value_counts() / len(designs)
singles = [c for c in controls.control if re.fullmatch(r"[A-Z]\\d+[A-Z]", c)]  # destabilizing singles, named by mutation
carried.reindex(KNOWN + singles).fillna(0).loc[lambda s: s > 0].plot.bar(figsize=(9, 3.5), color="tab:blue")
plt.ylabel("share of designs carrying it")
plt.show()"""),
    ("markdown", "## 7 · Does the backbone-aware score agree with ESM-2?"),
    ("code", """\
scored = scores.dropna(subset=["esm_if_ll"])
if scored.empty:
    print("no ESM-IF scores in scores.csv: score with ESM-IF first (step 8)")
else:
    colors = scored.group.map({**COLORS, "design": "tab:blue"})
    plt.figure(figsize=(7, 5))
    plt.scatter(scored.esm2_ll, scored.esm_if_ll, c=colors)
    for _, row in scored[scored.group != "design"].iterrows():
        plt.annotate(row.control, (row.esm2_ll, row.esm_if_ll), fontsize=7)
    plt.xlabel("esm2_ll")
    plt.ylabel("esm_if_ll")
    plt.show()"""),
    ("markdown", """\
## How to read this, and what not to conclude

- **ESM-2 measures "does this look like a natural protein", not "is it stable".** `esm2_ll` is averaged over all 263
  residues, 249 of which never change, so differences are tiny.
- **The less-stable controls are the test of the score.** If it cannot place them below the wild type and the stabilized
  ones, it says nothing about stability. Do not expect the stabilized controls to win either: DuraPETase gained 31 °C in
  the lab yet may score below most designs. A language-model score is a **filter and a prior**; only a melting curve, a
  stability predictor (FoldX, Rosetta) and finally the wet lab tell you a design is more stable.
- **ESM-IF at temperature 1.0 is exploratory.** It freely changes things the papers kept. Several of the 14 positions sit
  near the active site, so a more natural design may be less *active*. Lower `--param temperature` (e.g. `0.3`) for
  conservative designs, and check the catalytic residues before you order anything.
- **Circularity**: the region came from the known mutants, so "designs carrying S121E" says only that ESM-IF sometimes
  picks the residue the authors did, not that it found the position."""),
    ("markdown", """\
## Going to 5,000 designs

The size is one number in step 6 (`--param num_samples=5000`), but a different cost class: on a CPU 6–12 s per design is
**≈ 8–17 hours** (not run end to end); a GPU box is the realistic place (`--gpu any`), speed unverified. One structure is
one input item, so one run is one shard: to use more machines, submit several generate runs with different `seed`s and
concatenate their FASTA files. ESM-2 scoring 5,000 sequences is cheap; ESM-IF scoring is slow, so with many designs
score only the best few dozen by ESM-2 with ESM-IF (the CSV may leave `esm_if_ll` empty for the rest)."""),
]


def cell(kind: str, source: str) -> dict:
    body = {"cell_type": kind, "metadata": {}, "source": source.splitlines(keepends=True)}
    return body | ({"execution_count": None, "outputs": []} if kind == "code" else {})


def notebook() -> dict:
    return {
        "cells": [cell(kind, source) for kind, source in CELLS],
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
        "nbformat": 4,
        "nbformat_minor": 4,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default="data/petase", help="folder with the score CSVs (cells read it)")
    parser.add_argument("--out", default="data/petase/eda_and_analysis.ipynb")
    args = parser.parse_args()
    nb = notebook()
    for item in nb["cells"]:  # the folder the cells read
        item["source"] = [line.replace('DATA = "data/petase"', f'DATA = "{args.data}"') for line in item["source"]]
    with open(args.out, "w") as out:
        json.dump(nb, out, indent=1)
    print(f"{args.out}: {len(nb['cells'])} cells; open it with `pipenv run jupyter lab {args.out}` from the repo root")


if __name__ == "__main__":
    main()
