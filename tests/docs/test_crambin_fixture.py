"""`tests/fixtures/crambin_8.fasta` is what Tutorials 1-3 score with ESM-IF against `pdb_1CRN.pdb`. ESM-IF refuses a sequence whose
length differs from the backbone's, so this keeps the two files in step (a wrong letter in a header would mislead the reader too)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
THREE_TO_ONE = {"ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I",
                "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V"}


def crambin_chain() -> str:
    """The residues of 1CRN chain A, read from the CA atoms."""
    lines = (ROOT / "tests/protops_catalog/fixtures/pdb_1CRN.pdb").read_text().splitlines()
    return "".join(THREE_TO_ONE[line[17:20]] for line in lines if line.startswith("ATOM") and line[13:15] == "CA")


def records() -> list[tuple[str, str]]:
    blocks = (ROOT / "tests/fixtures/crambin_8.fasta").read_text().split(">")[1:]
    return [(block.splitlines()[0], "".join(block.splitlines()[1:])) for block in blocks]


def test_there_are_eight_sequences_as_long_as_the_structure_chain():
    wild_type = crambin_chain()
    assert len(records()) == 8
    assert {len(sequence) for _, sequence in records()} == {len(wild_type)}


def test_each_header_names_the_single_change_it_makes():
    wild_type = crambin_chain()
    first, *variants = records()
    assert first[1] == wild_type
    for header, sequence in variants:
        old, position, new = re.search(r"crambin ([A-Z])(\d+)([A-Z]):", header).groups()
        changed = [i + 1 for i, (a, b) in enumerate(zip(wild_type, sequence)) if a != b]
        assert changed == [int(position)] and wild_type[int(position) - 1] == old and sequence[int(position) - 1] == new
