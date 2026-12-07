"""The PETase example's helpers: the numbering check, the one-CSV export and the notebook generator."""

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "examples" / "petase"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_controls, scores_csv, make_notebook = load("make_controls"), load("scores_csv"), load("make_notebook")


def atom(number, residue, chain="A"):
    return f"ATOM      1  CA  {residue} {chain}{number:>4}       0.000   0.000   0.000  1.00  0.00           C"


@pytest.fixture
def pdb(tmp_path):
    path = tmp_path / "x.pdb"
    path.write_text("\n".join([atom(121, "SER"), atom(122, "GLY"), atom(5, "ALA", chain="B")]))
    return str(path)


def test_chain_a_reads_residue_numbers_and_letters_of_that_chain_only(pdb):
    assert make_controls.chain_a(pdb) == {121: "S", 122: "G"}


def test_mutate_applies_a_substitution_by_the_papers_numbering():
    assert make_controls.mutate({121: "S", 122: "G"}, ["S121E"]) == "EG"


def test_mutate_refuses_a_wild_type_letter_that_is_not_there():
    with pytest.raises(SystemExit, match="A121E: residue 121 is S, not A"):
        make_controls.mutate({121: "S"}, ["A121E"])


def test_every_published_variant_is_a_set_of_valid_substitutions():
    for mutations in make_controls.VARIANTS.values():
        assert all(m[0].isalpha() and m[1:-1].isdigit() and m[-1].isalpha() for m in mutations)
    assert set(make_controls.FAST) == set(make_controls.THERMO) | {"R224Q", "N233K"}


def test_names_substitutions_by_the_structures_numbers():
    assert scores_csv.mutations("SG", "EG") == ["S30E"]


def test_reads_fasta_by_first_word_of_the_header(tmp_path):
    fasta = tmp_path / "c.fasta"
    fasta.write_text(">wild_type 5XJH\nSG\n>x\nEG\n")
    assert scores_csv.read_fasta(str(fasta)) == {"wild_type": "SG", "x": "EG"}


def test_the_reported_less_stable_variants_are_in_the_controls():
    assert {"ThermoPETase+N246D", "GRAPE-S214H-D186H-I168R"} <= set(make_controls.VARIANTS)
    assert make_controls.THERMO_N246D == make_controls.THERMO + ["N246D"]


def test_notebook_is_valid_and_every_code_cell_parses(tmp_path, monkeypatch):
    out = tmp_path / "eda_and_analysis.ipynb"
    monkeypatch.setattr(sys, "argv", ["make_notebook.py", "--data", "elsewhere", "--out", str(out)])
    make_notebook.main()
    nb = json.loads(out.read_text())
    code = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
    assert nb["nbformat"] == 4 and code
    for source in code:
        ast.parse(source)
    assert 'DATA = "elsewhere"' in "".join(code)


def test_notebook_region_is_the_guides_fourteen_positions():
    assert len(make_notebook.REGION) == 14 and make_notebook.REGION == sorted(make_notebook.REGION)


def test_export_joins_every_score_per_sequence_with_name_group_and_substitutions(tmp_path):
    fasta = tmp_path / "c.fasta"
    fasta.write_text(">wild_type\nSG\n>E44K\nEG\n>ThermoPETase\nSA\n")
    designs = tmp_path / "d.csv"
    designs.write_text("sequence,esm2_ll,esm2_perplexity\nSG,-0.5,1.6\nAA,-0.4,1.5\nAA,-0.4,1.5\n")
    extra = tmp_path / "e.csv"
    extra.write_text("sequence,esm_if_ll\nSG,-0.8\n")
    out = tmp_path / "scores.csv"
    scores_csv.export(str(out), str(fasta), [str(designs), str(extra)])
    rows = {r["sequence"]: r for r in __import__("csv").DictReader(open(out))}
    assert list(rows) == ["SG", "AA"]
    assert rows["SG"]["group"] == "wild type" and rows["SG"]["esm_if_ll"] == "-0.8" and rows["SG"]["n_subs"] == "0"
    assert rows["AA"]["group"] == "design" and rows["AA"]["substitutions"] == "S30A G31A" and rows["AA"]["esm_if_ll"] == ""


def test_group_names_the_kind_of_control():
    assert [scores_csv.group(n) for n in (None, "wild_type", "DuraPETase", "ThermoPETase+N246D", "S121P")] == \
        ["design", "wild type", "stabilized", "less-stable variant", "destabilizing single"]
