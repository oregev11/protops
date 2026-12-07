"""Name-dispatched source registries: sequence sources and structure sources.

The repo's design idiom: one fixed interface per kind (`AccessionSource`,
`StructureSource`, base.py) registered by name, so adding a source never
changes the import endpoints or their callers. The two are separate so
each import endpoint only accepts sources of its own kind.
"""

from collections.abc import Callable

import httpx

from protops_catalog.sources.base import AccessionSource, StructureSource, UnknownSourceError

_SOURCES: dict[str, Callable[[httpx.Client], AccessionSource]] = {}
_STRUCTURE_SOURCES: dict[str, Callable[[httpx.Client], StructureSource]] = {}


def register_source(name: str, factory: Callable[[httpx.Client], AccessionSource]) -> None:
    _SOURCES[name] = factory


def get_source(name: str, client: httpx.Client) -> AccessionSource:
    return _lookup(_SOURCES, "sequence", name)(client)


def register_structure_source(name: str, factory: Callable[[httpx.Client], StructureSource]) -> None:
    _STRUCTURE_SOURCES[name] = factory


def get_structure_source(name: str, client: httpx.Client) -> StructureSource:
    return _lookup(_STRUCTURE_SOURCES, "structure", name)(client)


def _lookup(registry: dict, kind: str, name: str) -> Callable:
    try:
        return registry[name]
    except KeyError:
        raise UnknownSourceError(f"Unknown {kind} source {name!r}. Registered: {sorted(registry)}") from None
