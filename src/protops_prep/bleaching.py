"""Bleach items against a recipe and keep the bookkeeping.

`bleach_one` cleans one item and records what happened in a `prep` dict; `bleach_items` runs a list.
Both are pure: items in, items and notes out, so a runner on a GPU machine can bleach the raw
items the server sent it and a `submit` preview can do the same from catalog rows.

`prep` is `{"recipe": [...], "notes": {label: [note, ...]}, "skipped": [{"input", "step", "reason"}],
"sent": n}`; `sent` is filled by `bleach_items`.

Example:
    >>> items, prep = bleach_items([item], ["SEQ-9"], [{"step": "strip_gaps"}])
    >>> prep["sent"], prep["skipped"]
    (1, [])
"""

from protops_core import SequenceRecord
from protops_prep.recipe import Skipped, apply


def bleach_one(item: SequenceRecord, label: str, prep: dict) -> SequenceRecord | None:
    """Run `prep["recipe"]` on one item: the cleaned item (notes added under `label`), or None
    when the recipe can't clean it (its reason added to `prep["skipped"]`)."""
    result = apply(prep["recipe"], item)
    if isinstance(result, Skipped):
        prep["skipped"].append({"input": label, "step": result.step, "reason": result.reason})
        return None
    if result.notes:
        prep["notes"][label] = result.notes
    return result.item


def bleach_items(items: list[SequenceRecord], labels: list[str], recipe: list[dict]) -> tuple[list[SequenceRecord], dict]:
    """Bleach `items` (each named by its `labels` entry, e.g. `SEQ-9 + STR-3`) with `recipe`. Returns the
    items that remain and the `prep` record, `sent` counting them."""
    prep = {"recipe": recipe, "notes": {}, "skipped": []}
    kept = [cleaned for item, label in zip(items, labels) if (cleaned := bleach_one(item, label, prep)) is not None]
    prep["sent"] = len(kept)
    return kept, prep
