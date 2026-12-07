"""The bleaching step registry.

A step is one small cleaning function, registered by name, like storage targets
and import formats. Every step has the same shape::

    @step("drop_water", kind="structure")
    def drop_water(text: str) -> tuple[str, str | None]:
        ...                                      # returns the new text, and a note of what changed
                                                 # (None when nothing did), or raises Rejected

- **kind** says which part of an item it works on: `"structure"` (the PDB text)
  or `"sequence"` (the residue string). A step skips items without that part.
- **settings** are the function's keyword arguments with defaults (e.g.
  `drop_hetatm(text, keep=())`); a recipe can set them by name.
- **notes** say what changed ("removed 3 HOH"); **`Rejected(reason)`** skips
  the whole item ("X at position 6").

Example:
    >>> get_step("drop_water").kind
    'structure'
"""

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

StepKind = Literal["structure", "sequence"]
StepFunction = Callable[..., tuple[str, str | None]]


class Rejected(Exception):
    """Raised by a step: the item can't be fed to this model; `reason` says why."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    kind: StepKind
    fn: StepFunction
    settings: dict[str, object]  # setting name -> default

    @property
    def summary(self) -> str:
        """The first line of the step's docstring."""
        return (inspect.getdoc(self.fn) or "").splitlines()[0]


_STEPS: dict[str, Step] = {}


def step(name: str, kind: StepKind) -> Callable[[StepFunction], StepFunction]:
    """Register a step under `name`. Its settings are its keyword arguments with defaults."""

    def register(fn: StepFunction) -> StepFunction:
        if name in _STEPS:
            raise ValueError(f"step {name!r} is already registered")
        params = list(inspect.signature(fn).parameters.values())[1:]  # after the text argument
        if any(p.default is inspect.Parameter.empty for p in params):
            raise TypeError(f"step {name!r}: every setting needs a default")
        _STEPS[name] = Step(name, kind, fn, {p.name: p.default for p in params})
        return fn

    return register


def get_step(name: str) -> Step:
    """The registered step `name`; raises `ValueError` naming the registered ones."""
    try:
        return _STEPS[name]
    except KeyError:
        raise ValueError(f"unknown bleaching step {name!r}; registered: {', '.join(step_names())}") from None


def step_names() -> list[str]:
    return sorted(_STEPS)
