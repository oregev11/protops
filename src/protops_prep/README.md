# protops_prep: bleaching inputs for each model

Real inputs are rarely ready for a model. A structure from the PDB carries waters,
ligands and ions, atoms with alternative positions, and sometimes DNA chains; a
sequence carries gaps, `*`, lowercase letters, or letters like `X`. Every model is
picky in its own way, so protops **cleans ("bleaches") each input for that model**
before sending it.

- **Steps** are small named functions (below), registered like storage targets and
  import formats. Each does one thing and says what it changed ("removed 3 HOH"), or
  rejects the item with a reason ("X at position 6").
- **A recipe** is a model's ordered list of steps with their settings. Each model
  declares its own in its `main.py` (`ModelInfo(prep=[...])`, served on `/metadata`);
  a model that declares none gets `strip_gaps → reject_outside_alphabet(20 AAs)`.
  protops runs it on every input before `POST /run`. Catalog rows are never
  modified. See a model's recipe with `protops models inspect <image>` or in
  `models/<name>/README.md`.
- **Nothing is changed silently**: a residue is never deleted or replaced; an item a
  step can't clean is skipped with the reason.

**Structure handling: [Biopython](https://biopython.org) (`Bio.PDB`).** The structure
steps (`structure.py`) never edit PDB text by hand. Each one:
- parses the text with `PDBParser` into a structure → model → chain → residue → atom tree;
- writes it back out with `PDBIO`, through a `Select` subclass that answers "keep this
  chain / residue / atom?" (`drop_water` drops `HOH` residues, `first_altloc` keeps one
  position per atom, …);
- uses `Polypeptide.is_aa` to tell protein chains from DNA/RNA in `keep_chains`.

Biopython is a platform dependency only (`Pipfile`). Model images don't need it,
because bleaching runs before the input is sent.

```mermaid
flowchart LR
    %% INPUT
    Item["📄 One input item<br/>sequence and/or PDB text"]

    %% APPLICATION
    subgraph Prep["protops_prep.apply(recipe, item)"]
        S1["🧹 step 1"]
        S2["🧹 step 2"]
        Sn["🧹 …"]
    end

    %% DATA
    Clean["✅ Prepared<br/>clean item + notes"]
    Skip["⛔ Skipped<br/>step + reason"]

    %% FLOW
    Item --> S1 --> S2 --> Sn --> Clean
    S1 -.->|Rejected| Skip
    S2 -.->|Rejected| Skip

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class S1,S2,Sn app
    class Clean,Skip data
    class Item client
```

## Quickstart

```bash
# bleach a PDB file with a recipe and print what changed
PYTHONPATH=src pipenv run python -c "
from protops_core import SequenceRecord
from protops_prep import apply
pdb = open('tests/protops_prep/fixtures/mixed.pdb').read()
recipe = [{'step': 'keep_chains'}, {'step': 'first_altloc'}, {'step': 'drop_water'}, {'step': 'drop_hetatm', 'keep': ['HEM']}]
print(apply(recipe, SequenceRecord(item_id='1', structure=pdb)).notes)"
# -> ['keep_chains: dropped chain C (DNA)', 'first_altloc: dropped 1 alternate atom position',
#     'drop_water: removed 3 HOH', 'drop_hetatm: removed 1 SO4']
```

## Steps

Generated from the registry by the `dev_doc` developer utility (below); don't edit by hand.

<!-- steps:start -->
| Step | Works on | What it does | Settings (default) |
|---|---|---|---|
| `complete_backbone` | structure | Build the missing N, C and O of a C-alpha-only chain (Proteina output) from its CA trace: approximate, about 0.3 / 0.5 / 1.4 Å off. | — |
| `drop_hetatm` | structure | Remove ligands and ions (HETATM groups other than water), except the residue names in `keep` (e.g. HEM). | `keep=()` |
| `drop_water` | structure | Remove water molecules (HOH). | — |
| `first_altloc` | structure | Where an atom has alternative positions, keep only the first one. | — |
| `keep_chains` | structure | Keep the protein chains (`chains="protein"`), or only the chains named (`chains="A,B"`). | `chains='protein'` |
| `max_length` | sequence | Skip sequences longer than `limit` residues (the model's maximum input). | `limit=1022` |
| `reject_outside_alphabet` | sequence | Skip the item if a letter isn't in `alphabet`, naming it and its position (it never deletes or changes one). | `alphabet='ACDEFGHIKLMNPQRSTVWY'` |
| `strip_gaps` | sequence | Remove whitespace, alignment gaps (`-`, `.`) and a trailing stop (`*`), and uppercase. | — |
<!-- steps:end -->

## Public API

| Name | What it does |
|---|---|
| `apply(recipe, item)` | runs the recipe on one `SequenceRecord` → `Prepared(item, notes)` or `Skipped(step, reason, notes)` |
| `validate(recipe)` | raises `ValueError` for an unknown step or setting, before any input is touched |
| `@step(name, kind)` | registers a new step; its settings are its keyword arguments with defaults |
| `get_step(name)`, `step_names()` | look up the registry |

## Adding a step

1. Write a function `def my_step(text: str, setting=default) -> tuple[str, str | None]` in
   `structure.py` (PDB text) or a sequence module, decorated with
   `@step("my_step", kind="structure")`. Return the new text and a note (None when nothing
   changed), or raise `Rejected(reason)` to skip the item.
2. Give it a one-line docstring: it becomes the table row above.
3. Regenerate the tables: `PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc`.
4. Test it against `tests/protops_prep/fixtures/mixed.pdb`.

## Developer utility: `dev_doc.py`

Not part of bleaching, and never imported at run time. It regenerates the docs built
from code: the steps table above, and each model's recipe table in `models/<name>/README.md`
(read from `INFO` in its `main.py`). Run it after adding or changing a step, or after
changing a model's recipe:

```bash
PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc    # rewrites every generated table
```

`tests/protops_prep/test_dev_doc.py` fails while any of them is stale. That runs in the
pre-commit hook and in CI, so a forgotten regeneration stops the commit with the
command to run. (`protops_db.schema_doc` does the same for `docs/db-tables.md`.)

## Tests

```bash
pipenv run pytest -q tests/protops_prep     # no DB, no Docker
```
