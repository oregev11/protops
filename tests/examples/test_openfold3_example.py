"""The OpenFold3 example's notebook: it is valid and its cells run on sample folds."""

import importlib.util
import json
from pathlib import Path

import matplotlib
import numpy as np
import pytest

matplotlib.use("Agg")

ROOT = Path(__file__).resolve().parents[2] / "examples" / "openfold3"
spec = importlib.util.spec_from_file_location("make_notebook_of3", ROOT / "make_notebook.py")
make_notebook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_notebook)

CRYSTAL = ROOT / "1ubq.pdb"


def moved_copy(noise: float, plddt: float) -> str:
    """The crystal's PDB with every coordinate shaken by `noise` angstrom and the B-factor column set to `plddt`: a fake fold."""
    rng = np.random.default_rng(0)
    lines = []
    for line in CRYSTAL.read_text().splitlines():
        if line.startswith("ATOM"):
            xyz = [float(line[30:38]), float(line[38:46]), float(line[46:54])] + rng.normal(0, noise, 3)
            line = f"{line[:30]}{xyz[0]:8.3f}{xyz[1]:8.3f}{xyz[2]:8.3f}{line[54:60]}{plddt:6.2f}{line[66:]}"
        lines.append(line)
    return "\n".join(lines) + "\n"


@pytest.fixture
def data(tmp_path):
    for seed, noise, plddt in [(0, 3.0, 60.0), (1, 0.3, 92.0)]:
        (tmp_path / f"fold_s{seed}.pdb").write_text(moved_copy(noise, plddt))
        (tmp_path / f"fold_s{seed}.csv").write_text(
            f"id,parents,sequence,structure,openfold3_plddt_mean,openfold3_ptm\nid0,,MQIF,STR-{seed},{plddt},0.8\n")
    return tmp_path


def test_the_notebook_is_valid_nbformat_with_code_and_explanations():
    nb = make_notebook.notebook()
    assert nb["nbformat"] == 4 and {c["cell_type"] for c in nb["cells"]} == {"markdown", "code"}


def test_the_cells_run_top_to_bottom_on_folds(data):
    out = data / "folds_analysis.ipynb"
    assert make_notebook.main(["--data", str(data), "--ref", str(CRYSTAL), "--out", str(out)]) == 0
    namespace = {}
    for cell in json.loads(out.read_text())["cells"]:
        if cell["cell_type"] == "code":
            exec("".join(cell["source"]), namespace)
    assert float(namespace["pairs"]["RMSD between them (A)"].iloc[0]) > 1   # the shaken seeds disagree
    table = namespace["table"]
    assert list(table.index) == [0, 1]
    rmsd = table["C-alpha RMSD to crystal (A)"]
    assert rmsd[1] < 1 < rmsd[0]   # 0.3 A of noise per axis gives about 0.5 A; 3 A per axis gives about 5 A


def test_the_crystal_has_76_residues_and_the_kabsch_rmsd_of_a_rotated_copy_is_zero():
    xyz, _ = make_notebook_cells()["read_ca"](CRYSTAL)
    assert len(xyz) == 76
    angle = 0.7
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    assert make_notebook_cells()["rmsd"](xyz @ rotation + 5, xyz)[0] == pytest.approx(0, abs=1e-6)


def make_notebook_cells() -> dict:
    """The helper functions of the notebook's first code cell (`read_ca`, `rmsd`), executed on their own."""
    namespace = {}
    source = "".join(next(text for kind, text in make_notebook.CELLS if kind == "code"))
    exec(source.split("crystal, _ = read_ca(REF)")[0], namespace)
    return namespace
