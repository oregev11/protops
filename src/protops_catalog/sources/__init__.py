from protops_catalog.sources import pdb, uniprot  # noqa: F401 — register "uniprot" (sequence) and "pdb" (structure)
from protops_catalog.sources.base import (
    AccessionNotFoundError,
    AccessionSource,
    SourceUnavailableError,
    StructureSource,
    UnknownSourceError,
)
from protops_catalog.sources.registry import (
    get_source,
    get_structure_source,
    register_source,
    register_structure_source,
)

__all__ = [
    "AccessionNotFoundError",
    "AccessionSource",
    "SourceUnavailableError",
    "StructureSource",
    "UnknownSourceError",
    "get_source",
    "get_structure_source",
    "register_source",
    "register_structure_source",
]
