"""protops-prep: bleaching, i.e. cleaning each input the way a model needs it.

Small cleaning steps, registered by name (`registry.py`); a model declares an
ordered recipe of them, and `apply()` runs it on one input (`recipe.py`). It
never touches the DB: catalog rows stay as imported, and what was changed is
reported back as notes.

Example:
    >>> from protops_prep import apply
    >>> apply([{"step": "keep_chains"}, {"step": "drop_water"}], item).notes
    ['keep_chains: dropped chain C (DNA)', 'drop_water: removed 3 HOH']

Steps by kind: `structure.py` (PDB text, Biopython), `sequence.py` (residue strings).
"""

from protops_prep import sequence, structure  # noqa: F401 — register the steps
from protops_prep.bleaching import bleach_items, bleach_one
from protops_prep.recipe import Prepared, Recipe, Skipped, apply, validate, with_overrides
from protops_prep.registry import Rejected, Step, get_step, step, step_names

__all__ = ["Prepared", "bleach_items", "bleach_one", "Recipe", "Rejected", "Skipped", "Step", "apply", "get_step", "step", "step_names", "validate",
           "with_overrides"]
