"""Look at Proteina backbones without a structure tool: is it a believable C-alpha trace, how big, how much helix and strand?

    python3 -I examples/proteina/check_backbones.py data/proteina/*.pdb          # a table, one row per file
    python3 -I examples/proteina/check_backbones.py --csv data/proteina/*.pdb    # the same as CSV

Proteina writes C-alpha atoms only, so this checks what a CA trace can show (it is a sanity check, not designability):
- `ca_ca`: the distance between neighbouring CAs. Real chains sit at 3.80 A; a sample off that is broken.
- `break`: neighbours further than 4.2 A apart (a chain break) or closer than 3.4 A.
- `clash`: pairs of CAs more than 3 residues apart that sit closer than 3.5 A (real proteins stay above about 4 A).
- `rg` and `rg_expected`: radius of gyration against 2.2 * N^0.38 A, the usual size of a compact globular protein.
- `helix`, `strand`: the share of residues whose CA window looks like an alpha helix (i to i+3 about 5.0 A, i to i+4 about 6.2 A) or a
  beta strand (i to i+2 about 6.5-7.3 A, i to i+3 above 8.5 A). A proxy from distances alone, good to a few percent.
"""

import argparse
import sys
from pathlib import Path

import numpy as np


def read_ca(text: str) -> np.ndarray:
    """The CA coordinates of a PDB, one row per residue, in file order."""
    return np.array([[float(line[30:38]), float(line[38:46]), float(line[46:54])]
                     for line in text.splitlines() if line.startswith("ATOM") and line[12:16].strip() == "CA"]).reshape(-1, 3)


def secondary_structure(ca: np.ndarray) -> tuple[float, float]:
    """`(helix, strand)`: the share of residues (0-1) whose CA window looks like a helix or a strand.

    Example (an ideal alpha helix, 100 degrees and 1.5 A per residue on a 2.3 A radius):
        >>> t = np.arange(40) * np.radians(100)
        >>> helix = np.c_[2.3 * np.cos(t), 2.3 * np.sin(t), 1.5 * np.arange(40)]
        >>> round(secondary_structure(helix)[0], 2)
        1.0
    """
    n = len(ca)

    def gap(k):   # distance between residue i and i+k, for every i that has an i+k
        return np.linalg.norm(ca[k:] - ca[:-k], axis=1) if n > k else np.array([])

    d2, d3, d4 = gap(2), gap(3), gap(4)
    helix, strand = np.zeros(n, bool), np.zeros(n, bool)
    for i in range(len(d4)):
        if 4.3 <= d3[i] <= 5.7 and 5.3 <= d4[i] <= 7.1:   # i..i+4 wound like a helix
            helix[i:i + 5] = True
    for i in range(len(d3)):
        if 6.0 <= d2[i] <= 7.5 and d3[i] >= 8.5 and 6.0 <= d2[i + 1] <= 7.5:   # i..i+3 stretched like a strand
            strand[i:i + 4] = True
    return float(helix.mean()), float((strand & ~helix).mean())


def summarize(text: str) -> dict:
    """The numbers of one backbone (see the module docstring)."""
    ca = read_ca(text)
    n = len(ca)
    steps = np.linalg.norm(ca[1:] - ca[:-1], axis=1)
    far = np.linalg.norm(ca[:, None] - ca[None], axis=-1)
    far[np.abs(np.arange(n)[:, None] - np.arange(n)[None]) <= 3] = np.inf   # only residues more than 3 apart in the chain
    helix, strand = secondary_structure(ca)
    return {"residues": n, "ca_ca": round(float(steps.mean()), 2), "breaks": int(((steps > 4.2) | (steps < 3.4)).sum()),
            "clashes": int((far < 3.5).sum() // 2), "rg": round(float(np.sqrt(((ca - ca.mean(0)) ** 2).sum(1).mean())), 1),
            "rg_expected": round(2.2 * n ** 0.38, 1), "helix": round(helix, 2), "strand": round(strand, 2)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="geometry check of C-alpha backbones")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--csv", action="store_true", help="print CSV instead of a table")
    args = parser.parse_args(argv)
    rows = [{"file": path.name, **summarize(path.read_text())} for path in args.files]
    columns = list(rows[0])
    if args.csv:
        print(",".join(columns))
        print("\n".join(",".join(str(row[c]) for c in columns) for row in rows))
    else:
        width = max(len(row["file"]) for row in rows)
        print(f"{'file':<{width}}  " + "  ".join(f"{c:>11}" for c in columns[1:]))
        for row in rows:
            print(f"{row['file']:<{width}}  " + "  ".join(f"{row[c]:>11}" for c in columns[1:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
