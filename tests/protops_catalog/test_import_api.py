"""Tests for the fetch-by-accession import endpoints.

Upstreams are always mocked (`get_http_client` override). Acceptance
tests write through the rolled-back `db_session`; error paths
run on `Guard` and must never touch the DB.
"""

import httpx
import pytest

from protops_catalog.api import get_http_client
from protops_db.models import SequenceRow, Structure


@pytest.mark.integration
def test_import_uniprot_creates_a_sequence_row(db_api, db_session, mock_http, uniprot_entry):
    db_api.use(get_http_client, mock_http(lambda r: httpx.Response(200, json=uniprot_entry)))

    response = db_api.post("/api/sequences/import", params={"source": "uniprot", "accession": "P69905"})

    assert response.status_code == 201
    body = response.json()
    row = db_session.get(SequenceRow, body["item_id"])
    assert row is not None
    assert row.is_reference
    assert row.sequence == uniprot_entry["sequence"]["value"]
    assert row.source == "uniprot"
    assert row.organism == "Homo sapiens"
    assert row.annotations == {
        "accession": "P69905",
        "entry_name": "HBA_HUMAN",
        "protein_name": "Hemoglobin subunit alpha",
        "genes": ["HBA1", "HBA2"],
        "taxon_id": 9606,
    }
    assert body["source"] == "uniprot"


@pytest.mark.integration
def test_import_rejects_an_already_imported_accession(db_api, db_session, mock_http, uniprot_entry):
    db_api.use(get_http_client, mock_http(lambda r: httpx.Response(200, json=uniprot_entry)))
    params = {"source": "uniprot", "accession": "P69905"}

    assert db_api.post("/api/sequences/import", params=params).status_code == 201
    response = db_api.post("/api/sequences/import", params=params)

    assert response.status_code == 409
    assert "P69905" in response.json()["detail"]
    assert db_session.query(SequenceRow).filter(SequenceRow.source == "uniprot").count() == 1


@pytest.mark.integration
def test_import_pdb_stores_file_and_creates_structure_row(db_api, db_session, mock_http, pdb_1crn, tmp_path):
    db_api.use(get_http_client, mock_http(lambda r: httpx.Response(200, text=pdb_1crn)))

    response = db_api.post("/api/structures/import", params={"source": "pdb", "id": "1CRN"})

    assert response.status_code == 201
    body = response.json()
    structure = db_session.get(Structure, body["structure_id"])
    assert structure is not None
    assert structure.format == "pdb"
    assert structure.storage_uri == body["storage_uri"]
    # a key, not an absolute path, so another process with its own root can read it
    assert structure.storage_uri == f"structures/{structure.hid}.pdb"
    assert db_api.storage.get(structure.storage_uri) == pdb_1crn.encode()
    assert (tmp_path / structure.storage_uri).read_text() == pdb_1crn
    assert structure.sequence_id is None  # no sequence derived from it (review)
    assert "reference_sequence_id" not in body


@pytest.mark.integration
def test_import_pdb_is_structure_first_with_every_chain(db_api, db_session, mock_http, pdb_4hhb):
    db_api.use(get_http_client, mock_http(lambda r: httpx.Response(200, text=pdb_4hhb)))

    body = db_api.post("/api/structures/import", params={"source": "pdb", "id": "4HHB"}).json()

    assert list(body)[:3] == ["structure_id", "format", "storage_uri"]  # leads with the structure
    assert [c["id"] for c in body["chains"]] == ["A", "B", "C", "D"]
    assert all(c["is_protein"] for c in body["chains"])
    assert body["metadata"]["pdb_id"] == "4HHB"
    assert body["metadata"]["organism"] == "Homo sapiens"
    assert db_api.storage.get(body["storage_uri"]) == pdb_4hhb.encode()
    assert db_session.get(Structure, body["structure_id"]).sequence_id is None


@pytest.mark.integration
def test_import_pdb_without_a_protein_chain_is_stored_too(db_api, db_session):
    dna_only = "SEQRES   1 A    2   DA  DT\nEND\n"

    response = db_api.post(
        "/api/structures/import", params={"format": "pdb"}, files={"file": ("dna.pdb", dna_only.encode())}
    )

    assert response.status_code == 201
    assert [(c["id"], c["is_protein"]) for c in response.json()["chains"]] == [("A", False)]
    assert db_session.get(Structure, response.json()["structure_id"]).sequence_id is None


def test_pdb_is_not_a_sequence_source(api, mock_http):
    def handler(request):
        raise AssertionError("RCSB must not be called")

    api.use(get_http_client, mock_http(handler))

    response = api.post("/api/sequences/import", params={"source": "pdb", "accession": "1CRN"})

    assert response.status_code == 400
    assert "Unknown sequence source 'pdb'" in response.json()["detail"]


@pytest.mark.parametrize(
    ("path", "source", "upstream_status", "expected"),
    [
        ("/api/sequences/import", "nope", 200, 400),  # unknown source
        ("/api/sequences/import", "uniprot", 404, 404),  # unknown accession
        ("/api/sequences/import", "uniprot", 503, 502),  # UniProt down
        ("/api/structures/import", "pdb", 404, 404),  # unknown PDB id
        ("/api/structures/import", "pdb", 500, 502),  # RCSB down
    ],
)
def test_fetch_error_paths(api, mock_http, path, source, upstream_status, expected):
    api.use(get_http_client, mock_http(lambda r: httpx.Response(upstream_status, json={})))
    key = "accession" if "sequences" in path else "id"

    response = api.post(path, params={"source": source, key: "1CRN"})

    assert response.status_code == expected
    assert response.json()["detail"]


def test_structure_import_from_a_sequence_only_source_is_rejected(api, mock_http, uniprot_entry):
    api.use(get_http_client, mock_http(lambda r: httpx.Response(200, json=uniprot_entry)))

    response = api.post("/api/structures/import", params={"source": "uniprot", "id": "P69905"})

    assert response.status_code == 400
    assert "Unknown structure source 'uniprot'" in response.json()["detail"]


@pytest.mark.parametrize(
    ("path", "params"),
    [("/api/sequences/import", {"source": "uniprot"}), ("/api/structures/import", {"source": "pdb"})],
)
def test_fetch_without_accession_is_422(api, path, params):
    assert api.post(path, params=params).status_code == 422
