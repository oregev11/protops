"""`protops sequences import`: a FASTA / GenBank file into the catalog."""

import io
from pathlib import Path

import pytest
from sqlalchemy import func, select

from protops_cli.main import Context, main
from protops_db.handles import get_by_handle
from protops_db.models import SequenceRow

FIXTURES = Path(__file__).parents[1] / "protops_catalog" / "fixtures"
GENPEPT = FIXTURES / "genbank_NP_000508.gp"


def cli(argv, session=None):
    out = io.StringIO()
    code = main(argv, Context(out=out, make_session=lambda: session, make_storage=lambda: None))
    return code, out.getvalue()


def count(session) -> int:
    return session.scalar(select(func.count()).select_from(SequenceRow))


@pytest.mark.integration
def test_genpept_file_imports_with_its_organism(db_session):
    code, out = cli(["sequences", "import", str(GENPEPT)], db_session)

    assert code == 0, out
    first, summary = out.splitlines()
    handle, *rest = first.split()
    assert rest == ["142", "aa", "Homo", "sapiens"]
    assert summary == "imported 1 sequence (genbank)"
    row = get_by_handle(db_session, handle)
    assert row.annotations["features"] and row.organism == "Homo sapiens"


@pytest.mark.integration
def test_fasta_file_imports_every_record(db_session, tmp_path):
    fasta = tmp_path / "two.fa"
    fasta.write_text(">a\nMKTAYIAK\n>b\nGGGG\n")

    code, out = cli(["sequences", "import", str(fasta)], db_session)

    assert code == 0, out
    assert out.splitlines()[-1] == "imported 2 sequences (fasta)"
    assert [line.split()[1] for line in out.splitlines()[:2]] == ["8", "4"]


@pytest.mark.integration
def test_format_flag_overrides_the_suffix(db_session, tmp_path):
    renamed = tmp_path / "hba.txt"
    renamed.write_text(GENPEPT.read_text())

    code, out = cli(["sequences", "import", str(renamed), "--format", "genbank"], db_session)

    assert code == 0, out
    assert "Homo sapiens" in out


@pytest.mark.integration
def test_unparsable_file_fails_and_keeps_nothing(db_session, tmp_path, capsys):
    bad = tmp_path / "bad.gb"
    bad.write_text("this is not GenBank\n")
    before = count(db_session)

    code, _ = cli(["sequences", "import", str(bad)], db_session)

    assert code == 1
    assert "protops: error:" in capsys.readouterr().err
    assert count(db_session) == before


def test_non_utf8_file_is_a_runtime_error(tmp_path, capsys):
    binary = tmp_path / "seqs.fasta"
    binary.write_bytes(b"\x8b\x1f\x00 gzip, not text")

    assert cli(["sequences", "import", str(binary)])[0] == 1  # bad input, not bad usage
    assert "seqs.fasta: not UTF-8 text" in capsys.readouterr().err


def test_unknown_suffix_is_a_usage_error(tmp_path, capsys):
    notes = tmp_path / "notes.txt"
    notes.write_text(">a\nMK\n")

    assert cli(["sequences", "import", str(notes)])[0] == 2  # no DB needed: it stops before the import
    assert "pass the format explicitly" in capsys.readouterr().err


def test_missing_file_is_a_usage_error(capsys):
    assert cli(["sequences", "import", "nope.fasta"])[0] == 2
    assert "nope.fasta: file not found" in capsys.readouterr().err
