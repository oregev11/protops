"""Structure-first import model.

A structure file is the primary object: every chain plus header metadata.
It is stored on its own, not linked to any sequence: a structure can have
several chains, and which sequence goes with it is the user's call, not
something protops infers (review). Catalog-only: protops-core and
the model wire format are untouched.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Chain:
    id: str
    sequence: str
    is_protein: bool


@dataclass(frozen=True, slots=True)
class StructureRecord:
    content: str
    format: str
    metadata: dict = field(default_factory=dict)
    chains: list[Chain] = field(default_factory=list)
