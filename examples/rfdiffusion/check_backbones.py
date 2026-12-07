"""Is an RFdiffusion backbone a believable protein chain? Three checks on its C-alpha atoms, no model needed.

Example (step 3 of examples/rfdiffusion/README.md):
    pipenv run python examples/rfdiffusion/check_backbones.py data/rfdiffusion/*.pdb
    # file                  residues  CA-CA mean  CA-CA max  breaks  Rg (A)  expected Rg
    # data/rfdiffusion/STR-372.pdb  100     3.80       3.81       0   13.9    13.0

- **CA-CA distance**: neighbouring residues sit 3.8 A apart; a larger step is a break in the chain.
- **Radius of gyration** (Rg): how compact the chain is. Folded proteins follow about 2.2 * N^0.38 A (N = residues);
  an extended or exploded chain is far above it.
Needs numpy.
"""

import argparse
from pathlib import Path

import numpy as np

CA_CA = 3.8        # A between neighbouring C-alpha atoms
BREAK = 4.5        # A: a larger step is a chain break


def read_ca(path: Path) -> np.ndarray:
    """The C-alpha coordinates (n, 3) of the first chain of a PDB file."""
    atoms = [line for line in Path(path).read_text().splitlines() if line.startswith("ATOM") and line[12:16].strip() == "CA"]
    atoms = [line for line in atoms if line[21] == atoms[0][21]]
    return np.array([[float(line[30:38]), float(line[38:46]), float(line[46:54])] for line in atoms])


def check(ca: np.ndarray) -> dict:
    """Residues, the neighbour step (mean, max), the number of chain breaks, and Rg next to what a folded protein of this length has."""
    steps = np.linalg.norm(np.diff(ca, axis=0), axis=1)
    return {"residues": len(ca), "step_mean": float(steps.mean()), "step_max": float(steps.max()),
            "breaks": int((steps > BREAK).sum()),
            "rg": float(np.sqrt(((ca - ca.mean(0)) ** 2).sum(1).mean())), "rg_expected": 2.2 * len(ca) ** 0.38}


def main(argv: list[str] | None = None) -> list[dict]:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("backbones", nargs="+", type=Path, help="PDB files of RFdiffusion backbones")
    results = []
    print(f"{'file':<40}{'residues':>9}{'CA-CA mean':>12}{'CA-CA max':>11}{'breaks':>8}{'Rg (A)':>8}{'expected Rg':>13}")
    for path in parser.parse_args(argv).backbones:
        r = check(read_ca(path))
        results.append(r)
        print(f"{str(path):<40}{r['residues']:>9}{r['step_mean']:>12.2f}{r['step_max']:>11.2f}{r['breaks']:>8}"
              f"{r['rg']:>8.1f}{r['rg_expected']:>13.1f}")
    return results


if __name__ == "__main__":
    main()
