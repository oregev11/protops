"""Name-dispatched SequenceFormat registry (same idiom as the source registry)."""

from protops_catalog.formats.base import SequenceFormat, UnknownFormatError

_FORMATS: dict[str, SequenceFormat] = {}


def register_format(name: str, fmt: SequenceFormat) -> None:
    _FORMATS[name] = fmt


def get_format(name: str) -> SequenceFormat:
    try:
        return _FORMATS[name]
    except KeyError:
        raise UnknownFormatError(
            f"Unknown format {name!r}. Registered: {sorted(_FORMATS)}"
        ) from None
