"""Unit tests for the sequence and structure source registries."""

import httpx
import pytest

from protops_catalog.sources import (
    AccessionSource,
    StructureSource,
    UnknownSourceError,
    get_source,
    get_structure_source,
)
from protops_catalog.sources.pdb import PdbSource
from protops_catalog.sources.uniprot import UniProtSource


def test_get_source_dispatches_sequence_sources_by_name():
    with httpx.Client() as client:
        source = get_source("uniprot", client)
    assert isinstance(source, UniProtSource)
    assert isinstance(source, AccessionSource)


def test_get_structure_source_dispatches_structure_sources_by_name():
    with httpx.Client() as client:
        source = get_structure_source("pdb", client)
    assert isinstance(source, PdbSource)
    assert isinstance(source, StructureSource)


@pytest.mark.parametrize(
    ("get", "name", "listed"),
    [(get_source, "genbank-online", "uniprot"), (get_source, "pdb", "uniprot"), (get_structure_source, "uniprot", "pdb")],
)
def test_each_registry_only_knows_its_own_kind(get, name, listed):
    with httpx.Client() as client, pytest.raises(UnknownSourceError, match=listed):
        get(name, client)
