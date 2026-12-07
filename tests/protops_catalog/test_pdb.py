"""Unit tests for PDB parsing, StructureRecord and the RCSB PDB source, no network."""

import httpx
import pytest

from protops_catalog.formats.pdb import InvalidPdbError, parse_pdb
from protops_catalog.sources import AccessionNotFoundError, SourceUnavailableError
from protops_catalog.sources.pdb import PdbSource
from protops_catalog.structure import Chain

CRAMBIN = "TTCCPSIVARSNFNVCRLPGTPEAICATYTGCIIIPGATCPGDYAN"

THREE_CHAINS = """\
SEQRES   1 A    2   DA  DT
SEQRES   1 B    3  MET GLY LYS
SEQRES   1 C    2  ALA ALA
END
"""


def test_parse_pdb_returns_the_structure_with_metadata(pdb_1crn):
    structure = parse_pdb(pdb_1crn)

    assert structure.content == pdb_1crn
    assert structure.format == "pdb"
    assert structure.chains == [Chain("A", CRAMBIN, is_protein=True)]
    assert structure.metadata == {
        "pdb_id": "1CRN",
        "title": "water structure of a hydrophobic protein at atomic resolution. pentagon rings of water molecules in crystals of crambin",
        "method": "x-ray diffraction",
        "resolution": 1.5,
        "organism": "Crambe hispanica subsp. abyssinica",
    }


def test_parse_pdb_keeps_every_chain(pdb_4hhb):
    structure = parse_pdb(pdb_4hhb)

    assert [(c.id, len(c.sequence), c.is_protein) for c in structure.chains] == [
        ("A", 141, True), ("B", 146, True), ("C", 141, True), ("D", 146, True),
    ]
    assert structure.metadata["pdb_id"] == "4HHB"


def test_parse_pdb_flags_non_protein_chains():
    structure = parse_pdb(THREE_CHAINS)
    assert [(c.id, c.is_protein) for c in structure.chains] == [("A", False), ("B", True), ("C", True)]


def test_parse_pdb_without_any_chain_raises():
    with pytest.raises(InvalidPdbError):
        parse_pdb("END\n")


def test_fetch_downloads_uppercased_id(mock_http, pdb_1crn):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, text=pdb_1crn)

    structure = PdbSource(mock_http(handler)).fetch("1crn")

    assert requested == ["https://files.rcsb.org/download/1CRN.pdb"]
    assert structure.content == pdb_1crn
    assert structure.chains[0].sequence == CRAMBIN


def test_fetch_unknown_id_raises_not_found(mock_http):
    with pytest.raises(AccessionNotFoundError):
        PdbSource(mock_http(lambda r: httpx.Response(404))).fetch("9ZZZ")


def test_fetch_content_without_chains_raises_not_found(mock_http):
    source = PdbSource(mock_http(lambda r: httpx.Response(200, text="END\n")))
    with pytest.raises(AccessionNotFoundError):
        source.fetch("1CRN")


def test_fetch_upstream_error_raises_unavailable(mock_http):
    with pytest.raises(SourceUnavailableError):
        PdbSource(mock_http(lambda r: httpx.Response(500))).fetch("1CRN")


def test_fetch_network_error_raises_unavailable(mock_http):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(SourceUnavailableError):
        PdbSource(mock_http(handler)).fetch("1CRN")


@pytest.mark.parametrize("pdb_id", ["1CR", "ABCD", "1CRN/../x", "1CRNN"])
def test_fetch_rejects_invalid_id_without_calling_rcsb(mock_http, pdb_id):
    def handler(request):
        raise AssertionError("RCSB must not be called")

    with pytest.raises(AccessionNotFoundError):
        PdbSource(mock_http(handler)).fetch(pdb_id)
