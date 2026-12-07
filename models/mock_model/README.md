# mock_model

A mock model: no ML, it proves the pipeline end to end.
Like a real multi-task model (ESM-IF), it does **two tasks** in one image:

| Task | Output | Params |
|---|---|---|
| `score` | `length` and `hydrophobic_fraction` for each input | `delay_s` |
| `generate` | `num_per_input` point mutants per input (default 2), each with `parent_id` = its input; an empty input yields a `status="error"` item | `num_per_input`, `seed` (0), `delay_s` |

`delay_s` sleeps before each output, so a run lasts long enough to watch or cancel.

```bash
protops build mock_model                                     # build the image
scripts/smoke_model.sh mock_model 8790 score && scripts/smoke_model.sh mock_model 8790 generate   # walk the contract, per task
protops models inspect protops-model-mock-model:latest                # its tasks and bleaching recipe
```

## Bleaching recipe

What protops does to every input before sending it to this model (see
[bleaching](../../docs/deep-dives/bleaching.md)). Generated from `INFO` in `main.py`
(`PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc`); don't edit by hand.

<!-- recipe:start -->
| # | Step | Works on | Settings | What it does |
|---|---|---|---|---|
| 1 | `keep_chains` | structure | `chains='protein'` | Keep the protein chains (`chains="protein"`), or only the chains named (`chains="A,B"`). |
| 2 | `first_altloc` | structure | defaults | Where an atom has alternative positions, keep only the first one. |
| 3 | `drop_water` | structure | defaults | Remove water molecules (HOH). |
| 4 | `drop_hetatm` | structure | defaults | Remove ligands and ions (HETATM groups other than water), except the residue names in `keep` (e.g. HEM). |
| 5 | `strip_gaps` | sequence | defaults | Remove whitespace, alignment gaps (`-`, `.`) and a trailing stop (`*`), and uppercase. |
| 6 | `reject_outside_alphabet` | sequence | defaults | Skip the item if a letter isn't in `alphabet`, naming it and its position (it never deletes or changes one). |
| 7 | `max_length` | sequence | `limit=2000` | Skip sequences longer than `limit` residues (the model's maximum input). |
<!-- recipe:end -->
