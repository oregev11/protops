"""The ProteinMPNN example's notebook: it is valid and its cells run on a designs.csv."""

import importlib.util
import json
from pathlib import Path

import pytest

matplotlib = pytest.importorskip("matplotlib")   # the notebook's own packages are not in the Pipfile (see the README)
pytest.importorskip("pandas")
matplotlib.use("Agg")

ROOT = Path(__file__).resolve().parents[2] / "examples" / "proteinmpnn"
spec = importlib.util.spec_from_file_location("make_notebook", ROOT / "make_notebook.py")
make_notebook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_notebook)

NATIVE = "TTCCPSIVARSNFNVCRLPGTPEALCATYTGCIIIPGATCPGDYAN"
DESIGNS = [NATIVE[:10] + "EKYLELLKPGTPKEEAAKATGNIIIPGTTVPADYPY", NATIVE[:10] + "ERYLELRKPGTPDEEAAKATGYIIIPGTTYPADYPY"]


@pytest.fixture
def data(tmp_path):
    rows = "".join(f"id{i},STR-1,{seq},,{-1.3 - i / 10}\n" for i, seq in enumerate(DESIGNS))
    (tmp_path / "designs.csv").write_text("id,parents,sequence,structure,proteinmpnn_ll\n" + rows)
    (tmp_path / "designs_t0.6.csv").write_text("id,parents,sequence,structure,proteinmpnn_ll\n" + rows.replace("-1.3", "-1.9"))
    return tmp_path


def test_the_notebook_is_valid_nbformat_with_code_and_explanations():
    nb = make_notebook.notebook()
    assert nb["nbformat"] == 4 and {c["cell_type"] for c in nb["cells"]} == {"markdown", "code"}


def test_the_cells_run_top_to_bottom_on_a_designs_csv(data, capsys):
    out = data / "designs_msa.ipynb"
    assert make_notebook.main(["--data", str(data), "--out", str(out)]) == 0
    namespace = {}
    for cell in json.loads(out.read_text())["cells"]:
        if cell["cell_type"] == "code":
            exec("".join(cell["source"]), namespace)
    assert "fixed part kept in 2/2 designs" in capsys.readouterr().out
    assert namespace["summary"]["cysteines in the redesigned part"].sum() == 0
    assert list(namespace["by_temperature"].index) == [0.1, 0.6]   # designs.csv is T = 0.1; designs_t0.6.csv is found by its name


def test_the_design_sequences_of_the_test_are_the_native_length():
    assert all(len(seq) == len(NATIVE) for seq in DESIGNS)
