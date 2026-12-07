---
name: create-model-wrapper
description: Wrap a new model for protops — given a Hugging Face model id, a git repo URL, or a Docker image, write models/<name>/ (adapter, main, Dockerfile, README) plus its tests, then build and smoke-test the image. Use when the user says "wrap model X", "add model X to protops", or runs /create-model-wrapper.
---

# /create-model-wrapper

Turn "wrap model X" into a ready-to-run model image. The sources of truth are `models/README.md`
("Adding a model", "Container options"), `src/protops_model_harness/adapter.py` (what a task method
yields), `src/protops_core/tasks.py` (the registered tasks) and `docs/deep-dives/bleaching.md`.
Every model is the same two layers:
- the shared harness (`src/protops_model_harness`, never edited here);
- a per-model folder: `models/<name>/{adapter.py, main.py, Dockerfile, README.md}`.

The boilerplate comes from `scripts/new_model.py`. Your job is the model-specific half.

## 1. Pin down the inputs (ask only what you can't find out)
- **source**: the HF model id, git repo URL, or image ref.
- **source_type**: one of the following.
  - `huggingface` (Option 1): an HF id or an importable package.
  - `standalone-repo` (Option 2): research code with a CLI, no image.
  - `prebuilt-image` (Option 3): it ships its own Docker image, or its dependencies conflict with the harness.
- **tasks**: which registered tasks it does (`protops_core.tasks`: `generate`, `score`). A model can do several, one method per task. A task that isn't registered needs a registry entry in `protops_core/tasks.py` first (platform work, its own ticket), so stop and say so.
- **inputs**: does it read structures, sequences, or both? This decides `--structures` and the recipe.
- **name**: a short package name, e.g. `esm2` or `proteinmpnn`.

Read the model's own docs or model card before writing anything. Note:
- how to load it;
- its alphabet and maximum length;
- the exact call per task;
- the weight files and their size;
- whether it needs a GPU.

## 2. Scaffold
```bash
pipenv run python scripts/new_model.py <name> --source <ref> \
  --source-type <type> --task <task> [--task <task>] [--version <model version>] [--structures]
```
It writes `models/<name>/` and `tests/models/test_<name>.py`, and refuses an existing folder.
Every gap is marked with `TODO(create-model-wrapper)`.

## 3. Fill in the model-specific half
- **`adapter.py`**
  - `load()` loads once, from weights baked into the image. It never downloads at run time.
  - One `@task` method per task, yielding as in `src/protops_model_harness/adapter.py`:
    - **score**: keep `item_id`, fill `scores`. Metric names are prefixed with the model (`esm2_ll`).
    - **generate**: `item_id=None` and `parent_id=item.item_id`.
    - **one bad item**: `status="error"` with a message; the run carries on. Raise only when the whole run is broken.
  - Put the model calls (load, forward) behind small methods, so tests can swap in a fake (see `models/esm_if/adapter.py`).
- **`main.py`**
  - Set `version` to the exact weights name.
  - Fit the recipe to what the model needs. Steps are listed in `src/protops_prep/README.md`. For example, add `{"step": "max_length", "limit": N}` for a model with a context limit.
  - A model that needs a step that doesn't exist gets a new step in `protops_prep` (its own small PR), never cleaning code in the adapter.
- **`Dockerfile`**
  - Pin every dependency.
  - Bake the weights in.
  - Keep the harness `COPY` lines last, exactly as generated.
- **`README.md`**
  - One paragraph with a citation.
  - The task table: inputs, outputs, params with defaults.
  - **Example** (a copy-paste, runnable one; the scaffold leaves a `TODO` line per task):
    - one `protops run submit --model <name> --task <task> …` per task, with a real input (a short sequence as `seq:…`, or a committed `.pdb`);
    - one more per value of every mode-like param (`--param mode=…`, as in `models/rfdiffusion/README.md`), each with the params it also needs;
    - then `protops run wait RUN-n && protops run result RUN-n --format csv`, and what columns to expect.
    - Run each command once (local stack or `--model-endpoint`) and paste the command you ran, not one you think works.
  - Refresh the recipe block: `PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc`.
- **`tests/models/test_<name>.py`**
  - Replace the skip stub with tests of each task method using a fake model: no weights, no Docker. Use `tests/models/test_esm_if.py` as the pattern.
  - Cover one good item, one bad item, and each param.
- **`models/README.md`**: add a row to the Models table.

## 3a. Update the licence and third-party documents
A wrapper pulls in someone else's code and weights, so it is not done until the licence documents say so. Do this in the same PR.
- **`docs/model-licences.md`: add the model's row.** Columns: what the Dockerfile fetches (repo or Hugging Face id, **pinned** revision), the licence, and whether the image may go to a public registry.
  - Read the upstream **LICENSE file and the weights' own model card**, not a mirror or a blog. Link the source in the row.
  - If you could only find a statement second-hand (a mirror, a sibling repo), say so and write "confirm", as the other rows do; never write a licence you did not read.
  - Code and weights often differ: record both. Gated downloads (an access form) and "research or evaluation only", "non-commercial" or "academic only" terms go in the row in bold, with **no** under "redistribute".
  - Restrictive terms also go in `models/<name>/README.md` and as a comment in the Dockerfile; if the build needs the user to accept a licence, make it fail without an explicit `ACCEPT_<NAME>_LICENSE=yes`, as `models/rosetta_relax/Dockerfile` does.
- **`docs/third-party-licences.md`: only if you copy third-party files into the repo** (vendored code, an image, a font). Add a row with its source and licence, and keep the licence text next to the file. Anything the Dockerfile fetches at build time belongs in the model table above, not here.
- **A new Python dependency of the platform** (a change to `Pipfile` / `Pipfile.lock`, not a package only the model image installs): refresh the table with `pipenv run python scripts/audit_licences.py --markdown` and paste the rows between the markers. `tests/test_third_party_licences.py` fails if a row is missing, or if the package is GPL, AGPL, SSPL, non-commercial or has no licence.
- **A data file you commit** (an example input: `.pdb`, `.fasta`, `.a3m`, `.csv`, a notebook; not under `tests/`): add a row to the data licence table (`docs/data-licences.md`) with where it came from and why it may be redistributed (for example "PDB entry 1UBQ, CC0"). `tests/test_data_licences.py` fails for a data file without a row. Never commit weights.
- Run `pipenv run pytest tests/test_third_party_licences.py tests/test_data_licences.py -q` before the PR.

## 4. Build and smoke-test
```bash
protops build <name>                          # Option 1: builds protops-hf-base first if the machine has none
SMOKE_HEALTH_WAIT=120 scripts/smoke_model.sh <name> 8790 <task>   # once per task; SMOKE_STRUCTURE=<pdb> if it reads backbones
protops models inspect protops-model-<name>:latest                # /metadata: tasks + a valid recipe
pipenv run pytest -q tests/models/test_<name>.py tests/protops_prep/test_dev_doc.py
```

## 5. Recommend the minimal hardware
A user (and the `research` skill, which reads this) must know what to rent before the first run. Write a `## Hardware` section in
`models/<name>/README.md` and put the one-line answer in `models/README.md`'s row ("Wants a GPU" becomes "min T4 (16 GB)").
- **Measure, don't guess.** During the smoke test of each task (step 4) note the peak GPU memory (`nvidia-smi --query-gpu=memory.used
  --format=csv -l 1`, or `torch.cuda.max_memory_allocated()` in the adapter's log) at the largest input you support (the `max_length`
  limit) and the load time. No GPU at hand: take it from the model card and write **estimated, unmeasured**. Never present an estimate as measured.
- **One row per task or mode that differs** (a long-chain mode needs more than the default one), with 20-30 % headroom over the peak:

```markdown
## Hardware
| Task / mode | Peak GPU memory | Smallest GPU | EC2 type | Basis |
|---|---|---|---|---|
| `generate`, default (60 residues) | 6 GB | T4 (16 GB) | `g4dn.xlarge` | measured, RUN-n |
| `generate`, `long_chain` (800 residues) | 21 GB | A10G (24 GB) | `g5.xlarge` | estimated from the model card |
CPU: works / does not work (a 76-residue run took N min). Image: N GB; load time: N s.
```
- **Pick the smallest GPU in this table that fits the peak with headroom** (these are the types protops can rent; `src/protops_launchers/spotprice.py`):

| GPU (`--gpu`) | Memory | EC2 type | On-demand USD/h |
|---|---|---|---|
| `T4` | 16 GB | `g4dn.xlarge` | 0.526 |
| `L4` | 24 GB | `g6.xlarge` | 0.805 |
| `A10G` | 24 GB | `g5.xlarge` | 1.006 |

- Needs more than 24 GB, or a GPU generation the model requires (bf16 / flash attention needs an Ampere-or-newer card, so not a T4)? Say so in
  the section and in your report: `A100`/`H100` are priced for SkyPilot (`src/protops_launchers/skypilot.py`) but no EC2 type is wired in, so it
  is the user's call.
- Say what the model does on CPU, because a laptop is the cheapest place to try it.

## 6. Give the cloud a repository (Terraform)
ECR never creates a repository on push, so a new model needs `protops-model-<name>` (`_` → `-`) before `protops images push <name>` can work.
Nothing to hand-edit: `scripts/cloud/lib.sh` (`write_ecr_repositories`) lists one repository per `models/*/Dockerfile` for Terraform, so the
folder from step 2 is enough.
```bash
protops up --aws        # re-run it: terraform plans and creates the one new repository (cents; setup.md C.2.1)
aws ecr describe-repositories --repository-names protops-model-<name>     # the check that it exists
```
No hub, or a lab box instead of AWS: skip this step (`images push --to ssh:USER@HOST` needs no repository). Without it, `images push`
stops before uploading anything and says to run `protops up --aws` again.

## 7. Done when
- `grep -rn "TODO(create-model-wrapper)" models/<name> tests/models/test_<name>.py` finds nothing.
- The README's Example has a command per task and per mode value, and each one ran (no `TODO` left).
- The smoke test passes for every task, and `/metadata` lists the tasks and the recipe.
- The licence documents are updated (step 3a): the model's row in `docs/model-licences.md` names the licence you read and whether the image may be published.
- The model's tests pass, and the full fast suite (`pipenv run pytest -m "not integration"`) is green.
- `aws ecr describe-repositories --repository-names protops-model-<name>` finds the repository (cloud only; step 6).
- `models/<name>/README.md` has a `## Hardware` section (step 5) saying measured or estimated, and `models/README.md`'s row names the minimal GPU.
- Report: the image size, the load time, the minimal hardware, and one real output per task.
