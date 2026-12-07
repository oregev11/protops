"""Fetch-by-accession source contracts.

A source (`?source=...`) turns an external accession into a net-new
record: an `AccessionSource` into a `SequenceRecord` (sequence import),
a `StructureSource` into a `StructureRecord` (structure import).
The catalog endpoints never branch on which source is in play,
including on errors, which is why the errors below are source-agnostic.
"""

from typing import Protocol, runtime_checkable

from protops_catalog.structure import StructureRecord
from protops_core.sequence import SequenceRecord


class UnknownSourceError(Exception):
    """No source is registered under the requested name."""


class AccessionNotFoundError(Exception):
    """The source has no (active) entry for this accession."""


class SourceUnavailableError(Exception):
    """The source couldn't be reached or failed on its side."""


@runtime_checkable
class AccessionSource(Protocol):
    def fetch(self, accession: str) -> SequenceRecord:
        """Fetch `accession` and return it as a net-new `SequenceRecord`."""
        ...


@runtime_checkable
class StructureSource(Protocol):
    def fetch(self, accession: str) -> StructureRecord:
        """Fetch `accession` and return it as a net-new `StructureRecord`."""
        ...
