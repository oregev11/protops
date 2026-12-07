"""Every data file in the public tree (outside tests/) has a row in docs/data-licences.md, and nothing in it is over 5 MB.

One-liner: `pipenv run pytest tests/test_data_licences.py -q`
"""

import re
from pathlib import Path

from tests.test_repo_hygiene import ROOT, public_files

DATA_SUFFIXES = {".pdb", ".cif", ".mmcif", ".fasta", ".fa", ".a3m", ".csv", ".tsv", ".parquet", ".npz", ".npy", ".pt", ".ckpt", ".h5", ".pkl", ".ipynb"}
DOC = (ROOT / "docs" / "data-licences.md").read_text()


def data_files():
    return [f for f in public_files() if Path(f).suffix.lower() in DATA_SUFFIXES and not f.startswith("tests/")]


def listed(path: str) -> bool:
    """Named in the doc by its exact path, or by a `dir/*.ext` pattern, or by a `a, b` list in backticks."""
    if f"`{path}`" in DOC:
        return True
    return any(re.fullmatch(re.escape(p).replace(r"\*", "[^/]*"), path) for p in re.findall(r"`([^`]+)`", DOC) if "/" in p)


def test_there_are_data_files_to_check():
    assert any(f.startswith("data/petase/") for f in data_files())


def test_every_data_file_has_a_licence_row():
    missing = [f for f in data_files() if not listed(f)]
    assert missing == [], f"add a row to docs/data-licences.md for: {missing}"


def test_no_file_in_the_public_tree_is_over_5_mb():
    big = [f for f in public_files() if (ROOT / f).stat().st_size > 5 * 1024 * 1024]
    assert big == []
