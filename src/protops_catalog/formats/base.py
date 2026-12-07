"""SequenceFormat contract.

Each file format is a parser/writer pair registered by name, so adding
one (CSV today, anything later) never changes the import/export
endpoints or their callers.
"""

from typing import Protocol, runtime_checkable

from protops_core.sequence import SequenceRecord


class UnknownFormatError(Exception):
    """No format is registered under the requested name."""


class InvalidFileError(ValueError):
    """The uploaded content can't be parsed as the requested format."""


@runtime_checkable
class SequenceFormat(Protocol):
    media_type: str
    extension: str

    def parse(self, text: str) -> list[SequenceRecord]:
        """Parse a whole file into net-new records; raise `InvalidFileError` if unusable."""
        ...

    def write(self, records: list[SequenceRecord]) -> str:
        """Serialize records to this format."""
        ...
