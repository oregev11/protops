"""Did an RFdiffusion mode do what its name says? One check per mode on the backbones it wrote, no model needed.

Example (called by test_modes.sh, once per mode):
    pipenv run python examples/rfdiffusion/verify_mode.py motif_scaffolding data/rfdiffusion/motif/*.pdb --input examples/alphafold2/1ubq.pdb
    # motif_scaffolding  2 backbones  PASS
    #   [ok] 2 backbones (expected 2)
    #   [ok] motif kept: residues A23-34 re-appear in each backbone, RMSD 0.21 A (< 1.0)

Every mode also gets the generic chain check of check_backbones.py (3.8 A steps, no break, compact) on each chain.
Prints one line per check and a JSON line `RESULT {...}` that the report is built from; exits 1 if any check fails.
Needs numpy.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from check_backbones import check  # noqa: E402

# What each mode must show. Contigs/hotspots live here AND in test_modes.sh: keep the two in step.
DESIGN_LENGTH = 100                 # unconditional: the item is a 100-residue sequence
MOTIF = ("A", 23, 34)               # motif_scaffolding: ubiquitin's helix, contigs 15-25/A23-34/15-25
BINDER_LENGTH = (40, 60)            # binder: contigs A1-76/0 40-60
HOTSPOTS = [("A", 8), ("A", 44), ("A", 68)]


def read_chains(path: Path) -> dict[str, dict[int, np.ndarray]]:
    """`{chain: {residue number: CA xyz}}` of a PDB file."""
    chains: dict[str, dict[int, np.ndarray]] = {}
    for line in Path(path).read_text().splitlines():
        if line.startswith("ATOM") and line[12:16].strip() == "CA":
            xyz = np.array([float(line[30:38]), float(line[38:46]), float(line[46:54])])
            chains.setdefault(line[21], {})[int(line[22:26])] = xyz
    return chains


def rmsd(a: np.ndarray, b: np.ndarray) -> float:
    """RMSD of two (n, 3) point sets after the best rotation and shift (Kabsch)."""
    a, b = a - a.mean(0), b - b.mean(0)
    u, _, vt = np.linalg.svd(a.T @ b)
    rot = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    return float(np.sqrt((((a @ rot) - b) ** 2).sum(1).mean()))


def best_window(motif: np.ndarray, chain: np.ndarray) -> float:
    """The lowest RMSD of the motif against any stretch of the chain (same length, consecutive residues)."""
    n = len(motif)
    return min(rmsd(motif, chain[i:i + n]) for i in range(len(chain) - n + 1))


def ca_array(chain: dict[int, np.ndarray]) -> np.ndarray:
    return np.array([chain[k] for k in sorted(chain)])


def mode_checks(mode: str, designs: list[dict], source: dict | None) -> list[tuple[bool, str]]:
    """The (passed, message) checks that are specific to `mode`. `source` = the input PDB's chains."""
    out = []
    for i, d in enumerate(designs):
        chains = {c: ca_array(r) for c, r in d.items()}
        if mode == "unconditional":
            n = sum(len(c) for c in chains.values())
            out.append((len(chains) == 1 and n == DESIGN_LENGTH, f"design {i}: {len(chains)} chain, {n} residues (asked {DESIGN_LENGTH})"))
        elif mode == "partial_diffusion":
            ref, new = ca_array(source["A"]), chains["A"]
            if len(ref) != len(new):
                out.append((False, f"design {i}: {len(new)} residues, the input has {len(ref)}"))
                continue
            r = rmsd(ref, new)
            out.append((0.1 < r < 10, f"design {i}: same length ({len(new)}), RMSD to the input {r:.2f} A (changed, but still the same fold: 0.1 < RMSD < 10)"))
        elif mode == "motif_scaffolding":
            chain, lo, hi = MOTIF
            motif = ca_array({k: v for k, v in source[chain].items() if lo <= k <= hi})
            r = best_window(motif, chains["A"])
            out.append((r < 1.0, f"design {i}: motif {chain}{lo}-{hi} ({len(motif)} residues) re-appears in the {len(chains['A'])}-residue backbone, RMSD {r:.2f} A (< 1.0)"))
        elif mode == "binder":
            names = sorted(chains)
            target, binder = chains[names[0]], chains[names[-1]]
            ref = ca_array(source["A"])
            r = rmsd(ref, target) if len(ref) == len(target) else float("inf")
            out.append((len(names) == 2 and r < 0.5, f"design {i}: chains {names}, target chain = the input (RMSD {r:.2f} A < 0.5)"))
            lo, hi = BINDER_LENGTH
            out.append((lo <= len(binder) <= hi, f"design {i}: binder is {len(binder)} residues (asked {lo}-{hi})"))
            hot = np.array([source[c][k] for c, k in HOTSPOTS])
            near = float(np.linalg.norm(binder[:, None] - hot[None], axis=2).min()) if r < 0.5 else float("inf")
            out.append((near < 12, f"design {i}: closest binder CA to a hotspot is {near:.1f} A (< 12)"))
    return out


def verify(mode: str, files: list[Path], expected: int, source_pdb: Path | None) -> dict:
    """Run the generic and the mode checks; return {mode, passed, checks: [[ok, message]]}."""
    checks: list[tuple[bool, str]] = [(len(files) == expected, f"{len(files)} backbones (expected {expected})")]
    designs = [read_chains(f) for f in files]
    for f, d in zip(files, designs):
        for chain, residues in d.items():
            c = check(ca_array(residues))
            ok = c["breaks"] == 0 and 3.7 < c["step_mean"] < 3.9 and c["rg"] < 1.6 * c["rg_expected"] + (30 if len(d) > 1 else 0)
            checks.append((ok, f"{f.name} chain {chain}: {c['residues']} residues, CA-CA {c['step_mean']:.2f} A, {c['breaks']} breaks, Rg {c['rg']:.1f} (folded ~{c['rg_expected']:.1f})"))
    if designs and expected:
        checks += mode_checks(mode, designs, read_chains(source_pdb) if source_pdb else None)
    return {"mode": mode, "passed": all(ok for ok, _ in checks), "checks": [[ok, msg] for ok, msg in checks]}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("mode", choices=["unconditional", "partial_diffusion", "motif_scaffolding", "binder"])
    p.add_argument("backbones", nargs="*", type=Path)
    p.add_argument("--input", type=Path, help="the PDB the run was given (every mode but unconditional)")
    p.add_argument("--expected", type=int, default=2, help="how many backbones the run should have produced")
    a = p.parse_args(argv)
    result = verify(a.mode, a.backbones, a.expected, a.input)
    print(f"{a.mode}  {len(a.backbones)} backbones  {'PASS' if result['passed'] else 'FAIL'}")
    for ok, msg in result["checks"]:
        print(f"  [{'ok' if ok else 'FAIL'}] {msg}")
    print("RESULT " + json.dumps(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
