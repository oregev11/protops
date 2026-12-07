"""Recipes: a model's ordered list of steps, and running it on one item.

A recipe is plain data, the shape a model serves on `/metadata`::

    [{"step": "keep_chains", "chains": "protein"}, {"step": "drop_water"}, ...]

`validate()` checks it against the registry before any input is touched (an
unknown step or setting is an error, not a silent no-op). `apply()` runs it on
one item, in order, and collects what each step changed.

Example:
    >>> result = apply([{"step": "drop_water"}], SequenceRecord(item_id="1", structure=pdb_text))
    >>> result.notes
    ['drop_water: removed 3 HOH']
"""

import dataclasses
from dataclasses import dataclass, field

from protops_core import SequenceRecord
from protops_prep.registry import Rejected, get_step

Recipe = list[dict]


@dataclass(slots=True)
class Prepared:
    """The item after the recipe, and one note per step that changed something."""

    item: SequenceRecord
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Skipped:
    """The item can't be fed to the model: which step said so, and why."""

    step: str
    reason: str
    notes: list[str] = field(default_factory=list)  # what earlier steps had changed


def validate(recipe: Recipe) -> None:
    """Raise `ValueError` if a step is unknown, a setting doesn't exist, or an entry has no `step`."""
    for position, entry in enumerate(recipe, start=1):
        if "step" not in entry:
            raise ValueError(f"recipe entry {position} has no 'step': {entry}")
        known = get_step(entry["step"]).settings
        unknown = set(entry) - {"step"} - set(known)
        if unknown:
            raise ValueError(
                f"step {entry['step']!r} has no setting {', '.join(sorted(unknown))}; "
                f"its settings: {', '.join(known) or 'none'}"
            )


def with_overrides(recipe: Recipe, overrides: dict[str, dict]) -> Recipe:
    """`recipe` with some steps' settings changed for one run (`--prep step.setting=value`).

    Settings only: a step that isn't in the recipe is refused (a run can't add, remove or
    reorder steps, so it can't feed a model something it never declared it accepts), and
    an unknown setting fails `validate`.

    Example:
        >>> with_overrides([{"step": "keep_chains", "chains": "protein"}], {"keep_chains": {"chains": "B"}})
        [{'step': 'keep_chains', 'chains': 'B'}]
    """
    in_recipe = [entry["step"] for entry in recipe]
    for name in overrides:
        if name not in in_recipe:
            raise ValueError(
                f"--prep {name}: not in the model's recipe ({' → '.join(in_recipe) or 'empty'}); "
                "--prep only changes settings of the model's own steps"
            )
    changed = [{**entry, **overrides.get(entry["step"], {})} for entry in recipe]
    validate(changed)
    return changed


def apply(recipe: Recipe, item: SequenceRecord) -> Prepared | Skipped:
    """Run `recipe` on `item`, step by step; a step that rejects the item stops it there."""
    validate(recipe)
    notes: list[str] = []
    for entry in recipe:
        spec = get_step(entry["step"])
        field_name = "structure" if spec.kind == "structure" else "sequence"
        value = getattr(item, field_name)
        if not value:
            continue  # nothing of this kind on this item (e.g. a sequence-only item)
        settings = {k: v for k, v in entry.items() if k != "step"}
        try:
            value, note = spec.fn(value, **settings)
        except Rejected as exc:
            return Skipped(spec.name, exc.reason, notes)
        item = dataclasses.replace(item, **{field_name: value})
        if note:
            notes.append(f"{spec.name}: {note}")
    return Prepared(item, notes)
