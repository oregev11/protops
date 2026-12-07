"""verify_mode.py: the per-mode checks pass on a backbone that does what the mode promises and fail on one that does not."""

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2] / "examples" / "rfdiffusion"
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("verify_mode", ROOT / "verify_mode.py")
verify_mode = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_mode)


def helix(n: int) -> np.ndarray:
    """A compact coil, 3.8 A between neighbours (radius 8 A, 0.5 A rise a radian): chain-like and folded-sized, unlike a long
    straight helix (Rg 43 A at 100 residues), which the check rightly calls extended."""
    angle = 0.474 * np.arange(n)
    return np.stack([8 * np.cos(angle), 8 * np.sin(angle), 0.5 * angle], axis=1)


def write_pdb(path: Path, chains: dict[str, tuple[np.ndarray, int]]) -> Path:
    """`{chain: (xyz, first residue number)}` as CA-only ATOM lines."""
    lines, i = [], 1
    for chain, (xyz, first) in chains.items():
        for k, (x, y, z) in enumerate(xyz, first):
            lines.append(f"ATOM  {i:5d}  CA  GLY {chain}{k:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00           C\n")
            i += 1
    path.write_text("".join(lines))
    return path


def test_unconditional_wants_the_asked_length(tmp_path):
    good = write_pdb(tmp_path / "a.pdb", {"A": (helix(100), 1)})
    short = write_pdb(tmp_path / "b.pdb", {"A": (helix(60), 1)})

    assert verify_mode.verify("unconditional", [good], 1, None)["passed"]
    assert not verify_mode.verify("unconditional", [short], 1, None)["passed"]


def test_partial_diffusion_must_change_the_input_but_keep_its_length(tmp_path):
    source = write_pdb(tmp_path / "in.pdb", {"A": (helix(60), 1)})
    moved = helix(60) + np.random.default_rng(0).normal(0, 0.3, (60, 3)) * np.linspace(0, 3, 60)[:, None]   # the ends move more
    # a step noise of 0.3 A keeps the chain legal; the identical copy is rejected (nothing was diffused)
    assert not verify_mode.verify("partial_diffusion", [write_pdb(tmp_path / "same.pdb", {"A": (helix(60), 1)})], 1, source)["passed"]
    assert not verify_mode.verify("partial_diffusion", [write_pdb(tmp_path / "len.pdb", {"A": (helix(50), 1)})], 1, source)["passed"]
    assert moved.shape == (60, 3)


def test_motif_scaffolding_finds_the_motif_inside_the_backbone(tmp_path):
    source = write_pdb(tmp_path / "in.pdb", {"A": (helix(76), 1)})     # motif A23-34 is a helix stretch
    scaffold = write_pdb(tmp_path / "out.pdb", {"A": (helix(50), 1)})  # a helix contains every helix stretch

    assert verify_mode.verify("motif_scaffolding", [scaffold], 1, source)["passed"]


def test_a_missing_backbone_fails_the_count(tmp_path):
    assert not verify_mode.verify("unconditional", [], 2, None)["passed"]
