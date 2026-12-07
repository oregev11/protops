"""The rosetta_relax example's notebook and scoring script: valid, and its cells run on a fake relaxed copy."""

import importlib.util
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pytest

matplotlib.use("Agg")

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "examples" / "rosetta_relax"
CRYSTAL = REPO / "examples" / "alphafold2" / "1ubq.pdb"
spec = importlib.util.spec_from_file_location("make_notebook_relax", ROOT / "make_notebook.py")
make_notebook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_notebook)


def relaxed_copy(noise: float) -> str:
    """The crystal's protein atoms shaken by `noise` angstrom, plus what Rosetta adds: a hydrogen per residue (element column H, as
    `dump_pdb` writes them, with a digit-first name) so the notebook has to drop them."""
    rng = np.random.default_rng(0)
    lines = []
    for line in CRYSTAL.read_text().splitlines():
        if line.startswith("ATOM"):
            xyz = [float(line[30:38]), float(line[38:46]), float(line[46:54])] + rng.normal(0, noise, 3)
            line = f"{line[:30]}{xyz[0]:8.3f}{xyz[1]:8.3f}{xyz[2]:8.3f}{line[54:]}"
            lines.append(line)
            if line[12:16].strip() == "CA":
                lines.append(f"{line[:12]}1HA {line[16:76]} H  ")
    return "\n".join(lines) + "\n"


@pytest.fixture
def data(tmp_path):
    (tmp_path / "relaxed.pdb").write_text(relaxed_copy(0.3))
    (tmp_path / "scores.csv").write_text("id,parents,sequence,structure,rosetta_relax_rmsd_to_input,rosetta_relax_total_score\n,,,STR-2,0.5,-250.0\n")
    (tmp_path / "original_score.json").write_text(json.dumps({"scorefxn": "ref2015", "total_score": 30.0, "residues": 76}))
    return tmp_path


def run_cells(notebook_path: Path) -> dict:
    namespace = {}
    for cell in json.loads(notebook_path.read_text())["cells"]:
        if cell["cell_type"] == "code":
            exec("".join(cell["source"]), namespace)
    return namespace


def test_the_notebook_is_valid_nbformat_with_code_and_explanations():
    nb = make_notebook.notebook()
    assert nb["nbformat"] == 4 and {c["cell_type"] for c in nb["cells"]} == {"markdown", "code"}


def test_the_cells_run_top_to_bottom_and_compare_original_with_relaxed(data):
    out = data / "relax_analysis.ipynb"
    assert make_notebook.main(["--data", str(data), "--ref", str(CRYSTAL), "--out", str(out)]) == 0
    table = run_cells(out)["table"]["ubiquitin"]
    assert table["energy gained (REU)"] == pytest.approx(-280.0)
    assert 0.3 < table["C-alpha RMSD (A)"] < 1.0                    # 0.3 A of noise per axis is about 0.5 A
    assert table["all heavy atoms RMSD (A)"] < 1.0                  # the added hydrogens were ignored: all 602 atoms match
    assert len(run_cells(out)["shared"]) == 602


def test_the_rmsd_of_a_rotated_copy_is_zero_and_the_dihedral_has_the_right_sign():
    namespace = {}
    source = "".join(next(text for kind, text in make_notebook.CELLS if kind == "code"))
    exec(source.split("original, names = read_atoms(REF)")[0], namespace)
    xyz = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [2, 1, 1], [3, 3, 3]])
    rotation = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    assert namespace["rmsd"](xyz @ rotation + 5, xyz) == pytest.approx(0, abs=1e-6)
    assert namespace["dihedral"](np.array([0, 1, 0.0]), np.array([0, 0, 0.0]), np.array([1, 0, 0.0]), np.array([1, 0, 1.0])) == pytest.approx(90)


def test_score_input_keeps_protein_atoms_and_the_first_altloc_only(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyrosetta", type(sys)("pyrosetta"))      # PyRosetta exists only in the model image
    spec = importlib.util.spec_from_file_location("score_input", ROOT / "score_input.py")
    score_input = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(score_input)
    text = ("ATOM      1  N   MET A   1       0.0   0.0   0.0\nATOM      2  CA AMET A   1       1.0   0.0   0.0\n"
            "ATOM      3  CA BMET A   1       9.0   0.0   0.0\nHETATM    4  O   HOH A 101       5.0   0.0   0.0\n")
    kept = score_input.clean(text).splitlines()
    assert [line[12:16].strip() for line in kept] == ["N", "CA"] and "HOH" not in "".join(kept)
