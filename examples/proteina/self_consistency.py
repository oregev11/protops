"""Is a Proteina backbone designable? The standard check (scRMSD): design a sequence for it, fold the sequence, compare the fold to the backbone.

    python3 -I examples/proteina/self_consistency.py DESIGNS.csv FOLDS.csv --designs data/proteina/unconditional --folds data/proteina/esmfold

- `DESIGNS.csv`: `protops run result RUN-n --format csv` of the ProteinMPNN run (columns `parents` = the Proteina design STR-n, `sequence`).
- `FOLDS.csv`: the same for the ESMFold run on those sequences (columns `sequence`, `structure` = STR-m, `esmfold_plddt_mean`).
- `--designs` / `--folds`: folders with `STR-n.pdb` of the Proteina designs and of the ESMFold structures.

For every design it prints the best scRMSD over its sequences (C-alpha RMSD after the best superposition; under 2 Å is the usual "designable"
line), the mean pLDDT of that fold, and how many of its sequences fold within 2 Å. Proteina's own papers use 8 sequences per backbone.
"""

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np


def read_ca(text: str) -> np.ndarray:
    """The CA coordinates of a PDB, one row per residue, in file order."""
    return np.array([[float(line[30:38]), float(line[38:46]), float(line[46:54])]
                     for line in text.splitlines() if line.startswith("ATOM") and line[12:16].strip() == "CA"]).reshape(-1, 3)


def rmsd(a: np.ndarray, b: np.ndarray) -> float:
    """RMSD of two equal-length point sets after the best rigid superposition (Kabsch).

    Example (the same shape, turned and moved, is 0):
        >>> a = np.array([[0, 0, 0], [3.8, 0, 0], [3.8, 3.8, 0], [7.6, 3.8, 1.0]])
        >>> turn = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
        >>> round(rmsd(a, a @ turn.T + 5), 6)
        0.0
    """
    a, b = a - a.mean(0), b - b.mean(0)
    u, s, vt = np.linalg.svd(a.T @ b)
    s[-1] *= np.sign(np.linalg.det(u @ vt))   # no mirror image
    return float(np.sqrt(max((a ** 2).sum() + (b ** 2).sum() - 2 * s.sum(), 0.0) / len(a)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="self-consistency (scRMSD) of Proteina designs")
    parser.add_argument("designs_csv", type=Path)
    parser.add_argument("folds_csv", type=Path)
    parser.add_argument("--designs", type=Path, required=True, help="folder with the Proteina STR-n.pdb files")
    parser.add_argument("--folds", type=Path, required=True, help="folder with the ESMFold STR-n.pdb files")
    args = parser.parse_args(argv)

    parent_of = {row["sequence"]: row["parents"] for row in csv.DictReader(args.designs_csv.open())}
    per_design = defaultdict(list)   # design -> [(scRMSD, pLDDT)]
    for row in csv.DictReader(args.folds_csv.open()):
        design = parent_of.get(row["sequence"])
        fold, backbone = args.folds / f"{row['structure']}.pdb", args.designs / f"{design}.pdb"
        if design and fold.exists() and backbone.exists():
            a, b = read_ca(fold.read_text()), read_ca(backbone.read_text())
            if len(a) == len(b):
                per_design[design].append((rmsd(a, b), float(row["esmfold_plddt_mean"])))
    print(f"{'design':<10}{'sequences':>10}{'best scRMSD':>13}{'mean scRMSD':>13}{'pLDDT of best':>15}{'< 2 Å':>8}")
    for design, results in sorted(per_design.items()):
        best = min(results)
        print(f"{design:<10}{len(results):>10}{best[0]:>13.2f}{np.mean([r for r, _ in results]):>13.2f}{best[1]:>15.1f}"
              f"{sum(r < 2 for r, _ in results):>5}/{len(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
