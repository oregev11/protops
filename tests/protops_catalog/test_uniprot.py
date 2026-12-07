"""Unit tests for the UniProt source, against a mocked UniProt API."""

import httpx
import pytest

from protops_catalog.sources import AccessionNotFoundError, SourceUnavailableError
from protops_catalog.sources.uniprot import UniProtSource


def test_fetch_maps_entry_to_a_reference_record(mock_http, uniprot_entry):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, json=uniprot_entry)

    record = UniProtSource(mock_http(handler)).fetch("P69905")

    assert requested == ["https://rest.uniprot.org/uniprotkb/P69905.json"]
    assert record.item_id is None
    assert record.sequence == uniprot_entry["sequence"]["value"]
    assert record.source == "uniprot"
    assert record.organism == "Homo sapiens"
    assert record.annotations == {
        "accession": "P69905",
        "entry_name": "HBA_HUMAN",
        "protein_name": "Hemoglobin subunit alpha",
        "genes": ["HBA1", "HBA2"],
        "taxon_id": 9606,
    }


def test_fetch_uses_submission_name_and_skips_missing_fields(mock_http, uniprot_entry):
    entry = {
        **uniprot_entry,
        "proteinDescription": {"submissionNames": [{"fullName": {"value": "Uncharacterized protein"}}]},
    }
    del entry["genes"]

    record = UniProtSource(mock_http(lambda r: httpx.Response(200, json=entry))).fetch("P69905")

    assert record.annotations["protein_name"] == "Uncharacterized protein"
    assert "genes" not in record.annotations


@pytest.mark.parametrize("status", [400, 404])
def test_fetch_unknown_or_malformed_accession_raises_not_found(mock_http, status):
    source = UniProtSource(mock_http(lambda r: httpx.Response(status)))
    with pytest.raises(AccessionNotFoundError):
        source.fetch("Q00000")


def test_fetch_inactive_entry_raises_not_found(mock_http):
    inactive = {"entryType": "Inactive", "primaryAccession": "Q00000"}
    source = UniProtSource(mock_http(lambda r: httpx.Response(200, json=inactive)))
    with pytest.raises(AccessionNotFoundError, match="inactive"):
        source.fetch("Q00000")


def test_fetch_merged_entry_names_the_replacement_accessions(mock_http):
    # Real shape of P01922, a secondary accession of HBA_HUMAN.
    demerged = {
        "entryType": "Inactive",
        "primaryAccession": "P01922",
        "inactiveReason": {"inactiveReasonType": "DEMERGED", "mergeDemergeTo": ["P69907", "P69906", "P69905"]},
    }
    source = UniProtSource(mock_http(lambda r: httpx.Response(200, json=demerged)))
    with pytest.raises(AccessionNotFoundError, match="use P69907, P69906, P69905 instead"):
        source.fetch("P01922")


def test_fetch_non_json_response_raises_unavailable(mock_http):
    source = UniProtSource(mock_http(lambda r: httpx.Response(200, text="<html>maintenance</html>")))
    with pytest.raises(SourceUnavailableError):
        source.fetch("P69905")


def test_fetch_upstream_error_raises_unavailable(mock_http):
    source = UniProtSource(mock_http(lambda r: httpx.Response(503)))
    with pytest.raises(SourceUnavailableError):
        source.fetch("P69905")


def test_fetch_network_error_raises_unavailable(mock_http):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(SourceUnavailableError):
        UniProtSource(mock_http(handler)).fetch("P69905")


@pytest.mark.parametrize("accession", ["../admin", "P699 05", "P69905?x=1", ""])
def test_fetch_rejects_unsafe_accession_without_calling_uniprot(mock_http, accession):
    def handler(request):
        raise AssertionError("UniProt must not be called")

    with pytest.raises(AccessionNotFoundError):
        UniProtSource(mock_http(handler)).fetch(accession)
